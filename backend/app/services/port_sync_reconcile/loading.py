"""Загрузка портов и VLAN пачками, блокировка строк портов на время записи (PostgreSQL: SELECT … FOR UPDATE)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import DeviceInterface, DeviceTypeVLAN, InterfaceGroup, PhysicalDevice, PhysicalDeviceVLAN, VLAN
from ..port_config import DEFAULT_VLAN_MODE, port_role
from ..port_sync_rules import PortFacts
from ..port_vlans import carries_all_vlans, effective_vlan_ids
from .model import _CHUNK, _Port


def _chunks(values: Sequence[str], size: int = _CHUNK):
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _lock_statement(interface_ids: Sequence[str]):
    """SELECT ... FOR UPDATE строк портов. Порядок по id — единый для всех применений, поэтому два одновременных применения
    с пересекающимися портами не блокируют друг друга взаимно. populate_existing обновляет уже загруженные в сессию
    объекты портов состоянием, которое видно после получения блокировки. На SQLite FOR UPDATE не рисуется (безопасный
    no-op): там запись и так сериализована блокировкой файла."""
    return (
        select(DeviceInterface)
        .where(DeviceInterface.id.in_(interface_ids))
        .order_by(DeviceInterface.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _lock_interfaces(session: Session, interface_ids: Sequence[str]) -> None:
    """Блокирует строки портов до конца транзакции: чужая правка этих портов ждёт commit применения, а применение, пришедшее
    после чужой правки, видит её результат. Порции идут по возрастанию id (глобально — тот же порядок, что внутри порции)."""
    for chunk in _chunks(sorted(set(interface_ids))):
        session.scalars(_lock_statement(chunk)).all()


def _load_by_ids(session: Session, model: Any, ids: Iterable[str]) -> dict[str, Any]:
    """Строки модели по id, порциями _CHUNK (ограничение числа параметров одного IN)."""
    found: dict[str, Any] = {}
    for chunk in _chunks(list(ids)):
        for row in session.scalars(select(model).where(model.id.in_(chunk))).all():
            found[row.id] = row
    return found


def _load_id_sets(session: Session, key_column: Any, value_column: Any, keys: Iterable[str]) -> dict[str, set[str]]:
    """Пары (ключ, значение) как «ключ → множество значений», порциями _CHUNK."""
    sets: dict[str, set[str]] = {}
    for chunk in _chunks(list(keys)):
        for key, value in session.execute(select(key_column, value_column).where(key_column.in_(chunk))).all():
            sets.setdefault(key, set()).add(value)
    return sets


@dataclass(frozen=True)
class _PortLookups:
    """Загруженное вокруг портов: по нему из строки порта собирается _Port."""

    devices: dict[str, PhysicalDevice]
    groups: dict[str, InterfaceGroup]
    device_vlans: dict[str, set[str]]  # VLAN, назначенные устройству
    type_vlans: dict[str, set[str]]  # VLAN, назначенные типу устройства
    assigned: dict[str, set[str]]  # VLAN порта: выбранные или, при «Все VLAN», все VLAN его устройства
    vlans: dict[str, VLAN]

    def build(self, iface: DeviceInterface) -> _Port:
        device = self.devices.get(iface.physical_device_id)
        assigned = self.assigned.get(iface.id, set())
        allowed = (self.device_vlans.get(device.id, set()) | self.type_vlans.get(device.device_type_id, set())) if device else set()
        facts = PortFacts(
            role=port_role(iface),
            mode=iface.vlan_mode or DEFAULT_VLAN_MODE,
            vlans=frozenset(self.vlans[v].vlan_id for v in assigned if v in self.vlans),
            # «Все VLAN» — сохраняемый признак порта (галочка в форме устройства), а не вывод из набора VLAN.
            all_vlans=carries_all_vlans(iface),
        )
        group = self.groups.get(iface.group_id) if iface.group_id else None
        return _Port(iface, device, group, assigned, allowed, facts)


def _load_ports(session: Session, interface_ids: Sequence[str]) -> tuple[dict[str, _Port], dict[str, VLAN]]:
    """Порты вместе со всем, что нужно для условий правил и для записи: устройство, группа, назначенные
    VLAN и VLAN, доступные устройству. Несколько запросов на весь набор портов, а не по запросу на порт."""
    ids = list(dict.fromkeys(interface_ids))
    interfaces = _load_by_ids(session, DeviceInterface, ids)
    device_ids = list({i.physical_device_id for i in interfaces.values()})
    devices = _load_by_ids(session, PhysicalDevice, device_ids)
    device_vlans = _load_id_sets(session, PhysicalDeviceVLAN.physical_device_id, PhysicalDeviceVLAN.vlan_id, device_ids)
    type_vlans = _load_id_sets(session, DeviceTypeVLAN.device_type_id, DeviceTypeVLAN.vlan_id, {d.device_type_id for d in devices.values()})
    groups = _load_by_ids(session, InterfaceGroup, {i.group_id for i in interfaces.values() if i.group_id})
    # VLAN порта: выбранные (interface_vlans) или, у порта с «Все VLAN», все VLAN его устройства (services/port_vlans.py).
    assigned = effective_vlan_ids(session, ids)
    vlans = _load_by_ids(session, VLAN, set().union(*assigned.values(), *device_vlans.values(), *type_vlans.values()))
    lookups = _PortLookups(devices, groups, device_vlans, type_vlans, assigned, vlans)
    return {iface.id: lookups.build(iface) for iface in interfaces.values()}, vlans
