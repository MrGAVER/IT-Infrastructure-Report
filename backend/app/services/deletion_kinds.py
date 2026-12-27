"""Виды записей для каскадного удаления (cascade_delete.py): стеки устройств, домены VLAN, типы устройств, ВМ, контейнеры.

Правило то же, что у устройства и ИС: вложенные строки удаляются вместе с записью; самостоятельные записи не удаляются никогда —
они либо теряют ссылку («detach»: VLAN домена становятся локальными), либо мешают удалению, пока их не перенесут или не отвяжут
(«blockers»: контейнеры и ИС на ВМ, ИС на контейнере, устройства и модели у типа).
Пример: preview(STACK, stack_id, session); remove(STACK, stack_id, session, plan_token)
"""

from __future__ import annotations


from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..constants import OwnerType, SourceType
from ..models import (
    VLAN,
    Container,
    DeployedSoftware,
    DeviceModel,
    DeviceStack,
    DeviceStackMember,
    DeviceStackVLAN,
    DeviceType,
    DeviceTypeVLAN,
    InformationSystem,
    InformationSystemSource,
    IPAddress,
    OpenPort,
    PhysicalDevice,
    ProtocolPortCatalog,
    SoftwareAsset,
    VirtualMachine,
    VLANDomain,
    VLANDomainDevice,
)
from .cascade_delete import CascadeKind, Sections
from .deletion_plan import PlanEntry, plan_entry
from .device_label import device_label


def _records_entry(key: str, label: str, records: list[tuple[str, str]]) -> PlanEntry:
    """Строка «blockers» с id каждой записи: по ним окно удаления переносит или отвязывает выбранные."""
    ordered = sorted(records, key=lambda record: record[1])
    entry = plan_entry(key, label, [name for _, name in ordered])
    entry.records = [{"id": record_id, "name": name} for record_id, name in ordered]
    return entry


def _device_names(device_ids: list[str], session: Session) -> list[str]:
    devices = session.scalars(select(PhysicalDevice).where(PhysicalDevice.id.in_(device_ids)))
    return sorted(device_label(device, fallback=device.id) for device in devices)


def _vlan_names(vlan_ids: list[str], session: Session) -> list[str]:
    vlans = session.scalars(select(VLAN).where(VLAN.id.in_(vlan_ids)).order_by(VLAN.vlan_id, VLAN.name))
    return [f"{vlan.vlan_id} {vlan.name}" for vlan in vlans]


def _systems_on(source_type: str, owner_id: str, session: Session) -> PlanEntry:
    query = (
        select(InformationSystem.id, InformationSystem.name)
        .join(InformationSystemSource, InformationSystemSource.information_system_id == InformationSystem.id)
        .where(InformationSystemSource.source_type == source_type, InformationSystemSource.owner_id == owner_id)
        .distinct()
    )
    return _records_entry("is_sources", "Информационные системы, размещённые здесь", [(i, n) for i, n in session.execute(query)])


# --- стек устройств ---------------------------------------------------------------------------------


def _describe_stack(stack: DeviceStack, session: Session) -> Sections:
    members = list(session.scalars(select(DeviceStackMember.physical_device_id).where(DeviceStackMember.stack_id == stack.id)))
    vlans = list(session.scalars(select(DeviceStackVLAN.vlan_id).where(DeviceStackVLAN.stack_id == stack.id)))
    return Sections(
        delete=[plan_entry("stack_vlans", "Общие настройки VLAN стека", _vlan_names(vlans, session))],
        detach=[plan_entry("devices", "Устройства перестанут быть участниками стека", _device_names(members, session))],
    )


def _remove_stack(stack: DeviceStack, session: Session) -> None:
    session.execute(delete(DeviceStackVLAN).where(DeviceStackVLAN.stack_id == stack.id))
    session.execute(delete(DeviceStackMember).where(DeviceStackMember.stack_id == stack.id))


# --- домен VLAN -------------------------------------------------------------------------------------


def _describe_domain(domain: VLANDomain, session: Session) -> Sections:
    members = list(session.scalars(select(VLANDomainDevice.physical_device_id).where(VLANDomainDevice.domain_id == domain.id)))
    vlans = list(session.scalars(select(VLAN.id).where(VLAN.domain_id == domain.id)))
    return Sections(
        detach=[
            plan_entry("devices", "Устройства перестанут входить в домен", _device_names(members, session)),
            plan_entry("vlans", "VLAN домена станут локальными (без домена)", _vlan_names(vlans, session)),
        ]
    )


def _remove_domain(domain: VLANDomain, session: Session) -> None:
    # VLAN, назначенные устройствам и портам, остаются назначенными: локальный VLAN допустим на любом устройстве.
    for vlan in session.scalars(select(VLAN).where(VLAN.domain_id == domain.id)):
        vlan.domain_id = None
    session.execute(delete(VLANDomainDevice).where(VLANDomainDevice.domain_id == domain.id))


# --- тип устройства ---------------------------------------------------------------------------------


def _describe_device_type(device_type: DeviceType, session: Session) -> Sections:
    vlans = list(session.scalars(select(DeviceTypeVLAN.vlan_id).where(DeviceTypeVLAN.device_type_id == device_type.id)))
    devices = list(session.scalars(select(PhysicalDevice.id).where(PhysicalDevice.device_type_id == device_type.id)))
    models = sorted(session.scalars(select(DeviceModel.model).where(DeviceModel.device_type_id == device_type.id)))
    return Sections(
        delete=[plan_entry("type_vlans", "VLAN, назначенные типу устройства", _vlan_names(vlans, session))],
        blockers=[
            plan_entry("devices", "Устройства этого типа", _device_names(devices, session)),
            plan_entry("device_models", "Модели этого типа", [model or "без названия" for model in models]),
        ],
    )


def _remove_device_type(device_type: DeviceType, session: Session) -> None:
    session.execute(delete(DeviceTypeVLAN).where(DeviceTypeVLAN.device_type_id == device_type.id))


# --- виртуальная машина и контейнер -----------------------------------------------------------------


def _describe_vm(vm: VirtualMachine, session: Session) -> Sections:
    owned = (IPAddress.owner_type == OwnerType.VIRTUAL_MACHINE, IPAddress.owner_id == vm.id)
    ports = session.execute(
        select(ProtocolPortCatalog.protocol_type, ProtocolPortCatalog.port)
        .join(OpenPort, OpenPort.protocol_catalog_id == ProtocolPortCatalog.id)
        .where(OpenPort.owner_type == OwnerType.VIRTUAL_MACHINE, OpenPort.owner_id == vm.id)
    )
    software = session.scalars(
        select(SoftwareAsset.name)
        .join(DeployedSoftware, DeployedSoftware.software_asset_id == SoftwareAsset.id)
        .where(DeployedSoftware.owner_type == OwnerType.VIRTUAL_MACHINE, DeployedSoftware.owner_id == vm.id)
    )
    containers = session.execute(select(Container.id, Container.name).where(Container.virtual_machine_id == vm.id))
    return Sections(
        delete=[
            plan_entry("ips", "Адреса", sorted(session.scalars(select(IPAddress.ip_address).where(*owned)))),
            plan_entry("open_ports", "Открытые порты", sorted(f"{protocol}/{port}" for protocol, port in ports)),
            plan_entry("software", "Установленное ПО", sorted(software)),
        ],
        blockers=[
            _records_entry("containers", "Контейнеры на этой ВМ", [(i, n) for i, n in containers]),
            _systems_on(SourceType.VM, vm.id, session),
        ],
    )


def _remove_vm(vm: VirtualMachine, session: Session) -> None:
    for model in (OpenPort, DeployedSoftware, IPAddress):
        session.execute(delete(model).where(model.owner_type == OwnerType.VIRTUAL_MACHINE, model.owner_id == vm.id))


def _describe_container(container: Container, session: Session) -> Sections:
    return Sections(blockers=[_systems_on(SourceType.CONTAINER, container.id, session)])


STACK = CascadeKind("device-stacks", DeviceStack, "Стек не найден", _describe_stack, _remove_stack, with_it="Вместе с ним")
VLAN_DOMAIN = CascadeKind("vlan-domains", VLANDomain, "Домен VLAN не найден", _describe_domain, _remove_domain, with_it="Вместе с ним")
DEVICE_TYPE = CascadeKind(
    "device-types",
    DeviceType,
    "Тип устройства не найден",
    _describe_device_type,
    _remove_device_type,
    with_it="Вместе с ним",
    blocked_hint="Сначала смените тип у этих устройств и моделей.",
)
VM = CascadeKind("vms", VirtualMachine, "Виртуальная машина не найдена", _describe_vm, _remove_vm, with_it="Вместе с ней")
CONTAINER = CascadeKind("containers", Container, "Контейнер не найден", _describe_container, with_it="Вместе с ним")
