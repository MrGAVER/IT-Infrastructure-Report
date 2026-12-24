"""Удаление физического устройства вместе с вложенными данными и предпросмотр: что будет удалено.

Общий DELETE /resources/devices/{id} не удаляет устройство, пока на него что-то ссылается (порты, VLAN, группы…): отвечает 409
со счётчиками. Пользователю же нужно удалить устройство целиком и заранее увидеть, что именно пропадёт. Здесь два шага:

1. build_deletion_plan() — только чтение: три списка.
   «delete» — что удалится вместе с устройством (порты, подинтерфейсы, IP, открытые порты, VLAN портов и устройства, группы портов,
   подключения портов, установленное ПО, членство в стеке и доменах VLAN);
   «detach» — записи других разделов, которые останутся, но потеряют ссылку на устройство (источник домена VLAN, привязка СКЗИ);
   «blockers» — то, что автоматически не решается: ВМ и контейнеры на устройстве, размещение информационных систем.
   Это самостоятельные записи со своими данными: сначала их переносят или удаляют сами, иначе удаление отклоняется (409).
2. delete_device_cascade() — выполняет удаление одной транзакцией: при любой ошибке откат целиком. Перед удалением самой записи
   вызывается assert_deletable(): если появилась ссылка, о которой этот модуль не знает (новая таблица с FK на устройство), удаление
   отклоняется, а не обходит защиту целостности (services/integrity.py).

Соседи по подключениям не затрагиваются: удаляется только запись подключения, порт соседнего устройства освобождается.
Пример: plan = build_deletion_plan(device_id, session); result = delete_device_cascade(device_id, session).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..constants import AuditAction, ErrorCode, OwnerType, SourceType
from ..models import (
    Connection,
    Container,
    CryptoProtectionMeans,
    DeployedSoftware,
    DeviceInterface,
    DeviceStack,
    DeviceStackMember,
    DeviceSubinterface,
    InformationSystem,
    InformationSystemSource,
    InterfaceGroup,
    InterfaceVLAN,
    IPAddress,
    OpenPort,
    PhysicalDevice,
    PhysicalDeviceVLAN,
    VirtualMachine,
    VLANDomain,
    VLANDomainDevice,
)
from .crud.audit_log import audit, describe_record
from .crud.deletion import assert_deletable
from .crud.interface_groups import _delete_stale_groups
from .crud.interfaces import _remove_stale_interfaces
from .device_label import device_label
from .integrity import format_referenced_message, integrity_error_response
from .db_locks import lock_for_write

# Сколько названий показывать у каждой строки предпросмотра: у коммутатора на 48 портов список имён не нужен целиком, остальное — счётчиком.
MAX_LISTED_ITEMS = 10


@dataclass
class PlanEntry:
    """Одна строка предпросмотра: что это (key, label), сколько (count) и первые названия (items)."""

    key: str
    label: str
    count: int = 0
    items: list[str] = field(default_factory=list)
    # Только у «blockers»: id и название каждой записи целиком (items обрезан) — по ним окно удаления переносит или отвязывает выбранные
    # (services/device_dependents.py).
    records: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"key": self.key, "label": self.label, "count": self.count, "items": self.items[:MAX_LISTED_ITEMS]}
        if self.records:
            data["records"] = self.records
        return data


def _entry(key: str, label: str, names: list[str]) -> PlanEntry:
    return PlanEntry(key=key, label=label, count=len(names), items=names)


def _ip_text(ip: IPAddress) -> str:
    return f"{ip.ip_address}/{ip.prefix_length}" if ip.prefix_length is not None else ip.ip_address


def _ports_and_subinterfaces(device_id: str, session: Session) -> tuple[list[DeviceInterface], list[DeviceSubinterface]]:
    ports = list(
        session.scalars(
            select(DeviceInterface)
            .where(DeviceInterface.physical_device_id == device_id)
            .order_by(DeviceInterface.sort_order, DeviceInterface.created_at, DeviceInterface.id)
        ).all()
    )
    port_ids = [p.id for p in ports]
    subs = (
        list(
            session.scalars(
                select(DeviceSubinterface).where(DeviceSubinterface.parent_interface_id.in_(port_ids)).order_by(DeviceSubinterface.name)
            ).all()
        )
        if port_ids
        else []
    )
    return ports, subs


def _connections_of_ports(port_ids: list[str], session: Session) -> list[Connection]:
    if not port_ids:
        return []
    return list(
        session.scalars(
            select(Connection).where(Connection.source_interface_id.in_(port_ids) | Connection.destination_interface_id.in_(port_ids))
        ).all()
    )


def _connection_labels(connections: list[Connection], own_port_ids: set[str], session: Session) -> list[str]:
    """«Gi0/1 → sw-2 (Gi0/24)»: свой порт и сосед, по которому понятно, какое подключение исчезнет."""
    if not connections:
        return []
    ids = {c.source_interface_id for c in connections} | {c.destination_interface_id for c in connections}
    ports = {p.id: p for p in session.scalars(select(DeviceInterface).where(DeviceInterface.id.in_(ids))).all()}
    devices = {
        d.id: d
        for d in session.scalars(select(PhysicalDevice).where(PhysicalDevice.id.in_({p.physical_device_id for p in ports.values()}))).all()
    }
    labels = []
    for c in connections:
        own_id, other_id = (
            (c.source_interface_id, c.destination_interface_id)
            if c.source_interface_id in own_port_ids
            else (
                c.destination_interface_id,
                c.source_interface_id,
            )
        )
        own, other = ports.get(own_id), ports.get(other_id)
        neighbor = devices.get(other.physical_device_id) if other else None
        suffix = "" if c.is_active is not False else " (неактивное)"
        labels.append(f"{own.name if own else '?'} → {device_label(neighbor, fallback='?')} ({other.name if other else '?'}){suffix}")
    return sorted(labels)


def _record_entry(key: str, label: str, rows: list[Any]) -> PlanEntry:
    names = [str(row.name) for row in rows]
    return PlanEntry(
        key=key, label=label, count=len(rows), items=names, records=[{"id": str(row.id), "name": str(row.name)} for row in rows]
    )


def _blockers(device_id: str, session: Session) -> list[PlanEntry]:
    vms = session.execute(
        select(VirtualMachine.id, VirtualMachine.name).where(VirtualMachine.physical_device_id == device_id).order_by(VirtualMachine.name)
    ).all()
    containers = session.execute(
        select(Container.id, Container.name).where(Container.physical_device_id == device_id).order_by(Container.name)
    ).all()
    placements = session.execute(
        select(InformationSystem.id, InformationSystem.name)
        .join(InformationSystemSource, InformationSystemSource.information_system_id == InformationSystem.id)
        .where(InformationSystemSource.source_type == SourceType.DEVICE, InformationSystemSource.owner_id == device_id)
        .distinct()
        .order_by(InformationSystem.name)
    ).all()
    entries = [
        _record_entry("vms", "Виртуальные машины на устройстве", list(vms)),
        _record_entry("containers", "Контейнеры на устройстве", list(containers)),
        _record_entry("is_sources", "Информационные системы, размещённые на устройстве", list(placements)),
    ]
    return [e for e in entries if e.count]


def build_deletion_plan(device_id: str, session: Session) -> dict[str, Any]:
    """Предпросмотр удаления устройства (только чтение). Пустые строки в ответ не попадают."""
    device = session.get(PhysicalDevice, device_id)
    if device is None:
        raise HTTPException(404, "Устройство не найдено")
    ports, subs = _ports_and_subinterfaces(device_id, session)
    port_ids = [p.id for p in ports]
    sub_ids = [s.id for s in subs]
    ip_rows = (
        list(
            session.scalars(
                select(IPAddress).where(
                    (IPAddress.owner_type == OwnerType.DEVICE_INTERFACE) & IPAddress.owner_id.in_(port_ids)
                    | (IPAddress.owner_type == OwnerType.DEVICE_SUBINTERFACE) & IPAddress.owner_id.in_(sub_ids)
                )
            ).all()
        )
        if port_ids
        else []
    )
    open_port_count = len(
        session.scalars(
            select(OpenPort.id).where(
                (OpenPort.owner_type == OwnerType.PHYSICAL_DEVICE) & (OpenPort.owner_id == device_id)
                | (OpenPort.owner_type == OwnerType.DEVICE_INTERFACE) & OpenPort.owner_id.in_(port_ids)
                | (OpenPort.owner_type == OwnerType.DEVICE_SUBINTERFACE) & OpenPort.owner_id.in_(sub_ids)
            )
        ).all()
    )
    port_vlan_count = (
        len(session.scalars(select(InterfaceVLAN.id).where(InterfaceVLAN.interface_id.in_(port_ids))).all()) if port_ids else 0
    )
    groups = session.scalars(
        select(InterfaceGroup.name).where(InterfaceGroup.physical_device_id == device_id).order_by(InterfaceGroup.name)
    ).all()
    connections = _connections_of_ports(port_ids, session)
    software = session.scalars(
        select(DeployedSoftware).where(DeployedSoftware.owner_type == OwnerType.PHYSICAL_DEVICE, DeployedSoftware.owner_id == device_id)
    ).all()
    device_vlan_count = len(session.scalars(select(PhysicalDeviceVLAN.id).where(PhysicalDeviceVLAN.physical_device_id == device_id)).all())
    stack_names = session.scalars(
        select(DeviceStack.name)
        .join(DeviceStackMember, DeviceStackMember.stack_id == DeviceStack.id)
        .where(DeviceStackMember.physical_device_id == device_id)
    ).all()
    domain_names = session.scalars(
        select(VLANDomain.name)
        .join(VLANDomainDevice, VLANDomainDevice.domain_id == VLANDomain.id)
        .where(VLANDomainDevice.physical_device_id == device_id)
        .order_by(VLANDomain.name)
    ).all()

    to_delete = [
        _entry("ports", "Порты", [p.name for p in ports]),
        _entry("subinterfaces", "Подинтерфейсы", [s.name for s in subs]),
        _entry("ips", "IP-адреса портов и подинтерфейсов", sorted(_ip_text(ip) for ip in ip_rows)),
        PlanEntry("open_ports", "Открытые порты и протоколы (устройства, портов, подинтерфейсов)", count=open_port_count),
        PlanEntry("port_vlans", "Назначения VLAN портам", count=port_vlan_count),
        _entry("groups", "Группы портов (с их VLAN, общими IP и открытыми портами)", [str(n) for n in groups]),
        _entry("connections", "Подключения портов (порты соседей освободятся)", _connection_labels(connections, set(port_ids), session)),
        PlanEntry("device_vlans", "VLAN устройства", count=device_vlan_count),
        PlanEntry("software", "Установленное ПО", count=len(software)),
        _entry("stack", "Членство в стеке", [str(n) for n in stack_names]),
        _entry("vlan_domains", "Участие в доменах VLAN", [str(n) for n in domain_names]),
    ]
    source_domains = session.scalars(
        select(VLANDomain.name).where(VLANDomain.source_device_id == device_id).order_by(VLANDomain.name)
    ).all()
    crypto = session.scalars(
        select(CryptoProtectionMeans.name).where(CryptoProtectionMeans.physical_device_id == device_id).order_by(CryptoProtectionMeans.name)
    ).all()
    to_detach = [
        _entry("domain_sources", "Домены VLAN: устройство перестанет быть источником", [str(n) for n in source_domains]),
        _entry("crypto_means", "Средства криптозащиты: привязка к устройству будет снята", [str(n) for n in crypto]),
    ]
    blockers = _blockers(device_id, session)
    return {
        "device": {"id": device.id, "label": device_label(device, fallback=device.id), "serial_number": device.serial_number},
        "delete": [e.as_dict() for e in to_delete if e.count],
        "detach": [e.as_dict() for e in to_detach if e.count],
        "blockers": [e.as_dict() for e in blockers],
        "can_delete": not blockers,
    }


def _summary(plan: dict[str, Any]) -> str:
    parts = [f"{entry['label'].split(' (')[0].lower()}: {entry['count']}" for entry in plan["delete"]]
    return "; ".join(parts)


def delete_device_cascade(device_id: str, session: Session) -> dict[str, Any]:
    """Удаляет устройство и всё, что показал build_deletion_plan() в «delete»; «detach» отвязывает. Одна транзакция.

    409 (REFERENCED_BY_OTHER_RECORDS), если есть «blockers»; ничего не изменено. Нерешённая ссылка, которой нет в плане, тоже 409 —
    из assert_deletable() перед самим удалением, с откатом уже сделанного."""
    lock_for_write(session)
    device = session.get(PhysicalDevice, device_id)
    if device is None:
        raise HTTPException(404, "Устройство не найдено")
    plan = build_deletion_plan(device_id, session)
    if plan["blockers"]:
        refs = [(entry["label"], entry["count"]) for entry in plan["blockers"]]
        raise HTTPException(
            409,
            detail={
                "code": ErrorCode.REFERENCED_BY_OTHER_RECORDS,
                "message": format_referenced_message(refs) + " Перенесите или удалите их, затем повторите.",
            },
        )
    details = f"Удаление записи: {describe_record(device)}. Вместе с ним: {_summary(plan) or 'вложенных данных нет'}"
    try:
        ports, _ = _ports_and_subinterfaces(device_id, session)
        port_ids = [p.id for p in ports]
        if port_ids:
            # Подключение — запись о связи двух портов, отдельно от самих портов: без неё порт не удалить (внешний ключ).
            session.execute(
                delete(Connection).where(Connection.source_interface_id.in_(port_ids) | Connection.destination_interface_id.in_(port_ids))
            )
            session.execute(delete(InterfaceVLAN).where(InterfaceVLAN.interface_id.in_(port_ids)))
        _delete_stale_groups(device_id, set(), session)
        # Порты вместе с подинтерфейсами, IP и открытыми портами (общая логика с удалением портов в форме устройства).
        _remove_stale_interfaces(ports, set(), session)
        session.flush()
        session.execute(delete(OpenPort).where(OpenPort.owner_type == OwnerType.PHYSICAL_DEVICE, OpenPort.owner_id == device_id))
        session.execute(
            delete(DeployedSoftware).where(DeployedSoftware.owner_type == OwnerType.PHYSICAL_DEVICE, DeployedSoftware.owner_id == device_id)
        )
        session.execute(delete(PhysicalDeviceVLAN).where(PhysicalDeviceVLAN.physical_device_id == device_id))
        session.execute(delete(VLANDomainDevice).where(VLANDomainDevice.physical_device_id == device_id))
        session.execute(delete(DeviceStackMember).where(DeviceStackMember.physical_device_id == device_id))
        session.execute(update(VLANDomain).where(VLANDomain.source_device_id == device_id).values(source_device_id=None))
        session.execute(
            update(CryptoProtectionMeans).where(CryptoProtectionMeans.physical_device_id == device_id).values(physical_device_id=None)
        )
        session.flush()
        assert_deletable("devices", device_id, session)
        session.delete(device)
        session.flush()
        audit(session, "devices", device_id, AuditAction.DELETE, details)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise integrity_error_response("devices", exc) from exc
    except Exception:
        session.rollback()
        raise
    return {"status": "deleted", "id": device_id}
