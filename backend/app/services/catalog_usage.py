"""Кто использует записи справочников экрана «Другие справочники»: счётчики по записям и список использующих.

«Использующая запись» — объект реестра, у которого выбрано значение справочника: устройство, модель, порт, ВМ, ИС и т. п.
Строки связующих таблиц пользователю не показываются — вместо них их владелец (протокол ИС → сама ИС, открытый порт → порт
устройства или ВМ). Объект, сославшийся несколько раз (ВМ с одной ОС и как гостевой, и как гипервизором; два открытых
порта с одним протоколом), считается один раз.

Число и список строятся из одного запроса (`_usage_pairs`), поэтому разойтись не могут. Новая связь со справочником
добавляется строкой в CATALOG_REFS — тест test_catalog_usage.py не даст о ней забыть.

Пример:
    usage_counts(session, "manufacturers")               # {"<id производителя>": 3, ...}; без использований — ключа нет
    usage_records(session, "manufacturers", "<id>")      # [UsageRecord("physical_device", "Физическое устройство", ...), ...]
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, Subquery, func, literal, select, union
from sqlalchemy.orm import InstrumentedAttribute, Session

from ..constants import OwnerType
from ..models import (
    Connection,
    DeployedSoftware,
    Department,
    DeviceInterface,
    DeviceModel,
    InformationSystem,
    InterfaceGroup,
    InterfaceGroupOpenPort,
    InterfaceGroupSubinterface,
    InterfaceGroupSubinterfaceOpenPort,
    ISDepartment,
    ISPlacementAsset,
    ISProtocol,
    Manufacturer,
    OpenPort,
    OperatingSystem,
    PhysicalDevice,
    SupportMethod,
    VirtualMachine,
)
from .device_connectivity import natural_key
from .device_label import device_label
from .integrity import INFORMATION_SYSTEM_OWNER, INTERFACE_GROUP_OWNER, OWNER_NAME_LOADERS

DEVICE_MODEL = "device_model"
OPERATING_SYSTEM = "operating_system"
CONNECTION = "connection"
SUPPORT_METHOD = "support_method"
DEPARTMENT = "department"

# Пачка значений в `IN (...)`: у СУБД ограничено число параметров запроса, а типом «Ethernet» могут пользоваться тысячи портов.
_BATCH = 500


@dataclass(frozen=True)
class CatalogRef:
    """Ссылка на запись справочника: колонка-FK и объект, который из-за неё использует значение."""

    column: InstrumentedAttribute[Any]
    user_id: InstrumentedAttribute[Any]
    # Тип использующего объекта; для полиморфных владельцев — колонка owner_type.
    kind: str | InstrumentedAttribute[Any]
    # (модель, условие) — если user_id лежит не в той таблице, что column.
    via: tuple[type, Any] | None = None

    def query(self) -> Select[Any]:
        kind = literal(self.kind) if isinstance(self.kind, str) else self.kind
        query = select(self.column.label("item_id"), kind.label("kind"), self.user_id.label("user_id"))
        if self.via is not None:
            query = query.join(*self.via)
        return query.where(self.column.is_not(None))


# Ключи — те же ресурсы, что в списке OTHER_CATALOGS экрана (frontend-vue/src/views/OtherCatalogsView.vue).
# DeviceTypeVLAN сюда не входит намеренно: это настройка самого типа устройства, она удаляется вместе с ним.
CATALOG_REFS: dict[str, tuple[CatalogRef, ...]] = {
    "device-types": (
        CatalogRef(PhysicalDevice.device_type_id, PhysicalDevice.id, OwnerType.PHYSICAL_DEVICE),
        CatalogRef(DeviceModel.device_type_id, DeviceModel.id, DEVICE_MODEL),
    ),
    "manufacturers": (
        CatalogRef(PhysicalDevice.manufacturer_id, PhysicalDevice.id, OwnerType.PHYSICAL_DEVICE),
        CatalogRef(DeviceModel.manufacturer_id, DeviceModel.id, DEVICE_MODEL),
    ),
    "device-models": (CatalogRef(PhysicalDevice.model_id, PhysicalDevice.id, OwnerType.PHYSICAL_DEVICE),),
    "os-categories": (CatalogRef(OperatingSystem.category_id, OperatingSystem.id, OPERATING_SYSTEM),),
    "operating-systems": (
        CatalogRef(PhysicalDevice.operating_system_id, PhysicalDevice.id, OwnerType.PHYSICAL_DEVICE),
        CatalogRef(VirtualMachine.operating_system_id, VirtualMachine.id, OwnerType.VIRTUAL_MACHINE),
        CatalogRef(VirtualMachine.hypervisor_os_id, VirtualMachine.id, OwnerType.VIRTUAL_MACHINE),
    ),
    "embedded-os": (CatalogRef(PhysicalDevice.embedded_os_id, PhysicalDevice.id, OwnerType.PHYSICAL_DEVICE),),
    "interface-types": (CatalogRef(DeviceInterface.interface_type_id, DeviceInterface.id, OwnerType.DEVICE_INTERFACE),),
    "interface-speeds": (CatalogRef(DeviceInterface.speed_id, DeviceInterface.id, OwnerType.DEVICE_INTERFACE),),
    "connection-types": (CatalogRef(Connection.connection_type_id, Connection.id, CONNECTION),),
    "protocol-port-catalog": (
        CatalogRef(OpenPort.protocol_catalog_id, OpenPort.owner_id, OpenPort.owner_type),
        CatalogRef(ISProtocol.protocol_catalog_id, ISProtocol.information_system_id, INFORMATION_SYSTEM_OWNER),
        CatalogRef(InterfaceGroupOpenPort.protocol_catalog_id, InterfaceGroupOpenPort.group_id, INTERFACE_GROUP_OWNER),
        CatalogRef(
            InterfaceGroupSubinterfaceOpenPort.protocol_catalog_id,
            InterfaceGroupSubinterface.group_id,
            INTERFACE_GROUP_OWNER,
            via=(InterfaceGroupSubinterface, InterfaceGroupSubinterface.id == InterfaceGroupSubinterfaceOpenPort.subinterface_id),
        ),
    ),
    "support-organizations": (
        CatalogRef(SupportMethod.support_organization_id, SupportMethod.id, SUPPORT_METHOD),
        CatalogRef(InformationSystem.support_organization_id, InformationSystem.id, INFORMATION_SYSTEM_OWNER),
    ),
    "support-methods": (CatalogRef(InformationSystem.support_method_id, InformationSystem.id, INFORMATION_SYSTEM_OWNER),),
    "crypto-protection-means": (
        CatalogRef(InformationSystem.crypto_protection_description_id, InformationSystem.id, INFORMATION_SYSTEM_OWNER),
    ),
    "software-assets": (CatalogRef(DeployedSoftware.software_asset_id, DeployedSoftware.owner_id, DeployedSoftware.owner_type),),
    "departments": (
        CatalogRef(Department.parent_id, Department.id, DEPARTMENT),
        CatalogRef(ISDepartment.department_id, ISDepartment.information_system_id, INFORMATION_SYSTEM_OWNER),
    ),
    "placement-assets": (
        CatalogRef(ISPlacementAsset.placement_asset_id, ISPlacementAsset.information_system_id, INFORMATION_SYSTEM_OWNER),
    ),
}


_NameLoader = Callable[[Session, set[str]], dict[str, str]]


def _join(*parts: str | None) -> str:
    return " ".join(p for p in parts if p)


def _model_names(session: Session, ids: set[str]) -> dict[str, str]:
    rows = session.execute(
        select(DeviceModel.id, Manufacturer.name, DeviceModel.model).join(Manufacturer).where(DeviceModel.id.in_(ids))
    )
    return {r.id: _join(r.name, r.model) for r in rows}


def _os_names(session: Session, ids: set[str]) -> dict[str, str]:
    rows = session.execute(select(OperatingSystem.id, OperatingSystem.name, OperatingSystem.version).where(OperatingSystem.id.in_(ids)))
    return {r.id: _join(r.name, r.version) for r in rows}


def _named(model: Any) -> _NameLoader:
    def load(session: Session, ids: set[str]) -> dict[str, str]:
        return {r.id: r.name for r in session.execute(select(model.id, model.name).where(model.id.in_(ids)))}

    return load


def _group_names(session: Session, ids: set[str]) -> dict[str, str]:
    """«устройство / группа»: одноимённые группы есть на разных устройствах."""
    rows = session.execute(
        select(InterfaceGroup.id, InterfaceGroup.name, PhysicalDevice.system_name, PhysicalDevice.serial_number)
        .join(PhysicalDevice, PhysicalDevice.id == InterfaceGroup.physical_device_id)
        .where(InterfaceGroup.id.in_(ids))
    )
    return {r.id: f"{device_label(r)} / {r.name}" for r in rows}


def _connection_names(session: Session, ids: set[str]) -> dict[str, str]:
    rows = session.execute(
        select(Connection.id, Connection.source_interface_id, Connection.destination_interface_id, Connection.is_active).where(
            Connection.id.in_(ids)
        )
    ).all()
    port_ids = {r.source_interface_id for r in rows} | {r.destination_interface_id for r in rows}
    ports = OWNER_NAME_LOADERS[OwnerType.DEVICE_INTERFACE](session, port_ids)
    return {
        r.id: f"{ports.get(r.source_interface_id, '?')} ↔ {ports.get(r.destination_interface_id, '?')}"
        + ("" if r.is_active else " (неактивно)")
        for r in rows
    }


# Тип использующего объекта → (подпись для пользователя, загрузчик имён).
USER_KINDS: dict[str, tuple[str, _NameLoader]] = {
    OwnerType.PHYSICAL_DEVICE: ("Физическое устройство", OWNER_NAME_LOADERS[OwnerType.PHYSICAL_DEVICE]),
    DEVICE_MODEL: ("Модель оборудования", _model_names),
    OwnerType.DEVICE_INTERFACE: ("Порт устройства", OWNER_NAME_LOADERS[OwnerType.DEVICE_INTERFACE]),
    OwnerType.DEVICE_SUBINTERFACE: ("Подинтерфейс", OWNER_NAME_LOADERS[OwnerType.DEVICE_SUBINTERFACE]),
    INTERFACE_GROUP_OWNER: ("Группа портов", _group_names),
    OwnerType.VIRTUAL_MACHINE: ("Виртуальная машина", OWNER_NAME_LOADERS[OwnerType.VIRTUAL_MACHINE]),
    INFORMATION_SYSTEM_OWNER: ("Информационная система", OWNER_NAME_LOADERS[INFORMATION_SYSTEM_OWNER]),
    OPERATING_SYSTEM: ("ОС / гипервизор", _os_names),
    CONNECTION: ("Подключение", _connection_names),
    SUPPORT_METHOD: ("Способ техподдержки", _named(SupportMethod)),
    DEPARTMENT: ("Подразделение", _named(Department)),
}


@dataclass(frozen=True)
class UsageRecord:
    kind: str
    kind_label: str
    id: str
    name: str


def _usage_pairs(resource: str) -> Subquery:
    """Уникальные тройки (item_id, kind, user_id) по всем ссылкам на справочник."""
    queries = [ref.query() for ref in CATALOG_REFS[resource]]
    # union (не union_all) убирает повторы между ссылками и внутри них; у одиночного запроса это делает distinct.
    return (union(*queries) if len(queries) > 1 else queries[0].distinct()).subquery("usage")


def usage_counts(session: Session, resource: str) -> dict[str, int]:
    """id записи справочника → число использующих объектов. Один запрос независимо от размера справочника."""
    pairs = _usage_pairs(resource)
    query = select(pairs.c.item_id, func.count()).group_by(pairs.c.item_id)
    return {item_id: count for item_id, count in session.execute(query)}


def _load_names(session: Session, loader: _NameLoader, ids: list[str]) -> dict[str, str]:
    names: dict[str, str] = {}
    for start in range(0, len(ids), _BATCH):
        names.update(loader(session, set(ids[start : start + _BATCH])))
    return names


def usage_records(session: Session, resource: str, item_id: str) -> list[UsageRecord]:
    """Объекты, использующие запись справочника: по типу, внутри типа — естественный порядок имён (Gi0/2 раньше Gi0/10)."""
    pairs = _usage_pairs(resource)
    ids_by_kind: dict[str, list[str]] = {}
    for kind, user_id in session.execute(select(pairs.c.kind, pairs.c.user_id).where(pairs.c.item_id == item_id)):
        ids_by_kind.setdefault(kind, []).append(user_id)

    records: list[UsageRecord] = []
    for kind, ids in ids_by_kind.items():
        # Неизвестный owner_type и удалённый владелец («грязные» данные) не выбрасываются: иначе список был бы короче числа.
        label, loader = USER_KINDS.get(kind, ("Неизвестный тип записи", None))
        names = _load_names(session, loader, ids) if loader else {}
        records.extend(UsageRecord(kind, label, i, names.get(i) or f"Запись не найдена ({i})") for i in ids)
    return sorted(records, key=lambda r: (r.kind_label, natural_key(r.name), r.id))
