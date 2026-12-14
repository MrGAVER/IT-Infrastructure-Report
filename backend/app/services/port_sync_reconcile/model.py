"""Модель плана согласования: предельные размеры, порт в снимке, запланированное изменение, план и части плана подключения."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...models import Connection, DeviceInterface, InterfaceGroup, PhysicalDevice
from ..port_config import PortRole
from ..port_sync_rules import PortFacts, RuleSpec


MAX_CONNECTION_IDS = 500


MAX_PREVIEW_ITEMS = 300  # размер страницы предпросмотра по умолчанию и его верхняя граница


_CHUNK = 400  # число id в одном IN-запросе (у SQLite/psycopg число параметров ограничено)


_OUTCOME_ORDER = {"auto": 0, "blocked": 1, "manual": 2, "ignored": 3, "none": 4, "skipped": 5}


@dataclass
class _Port:
    iface: DeviceInterface
    device: PhysicalDevice | None
    group: InterfaceGroup | None
    vlan_ids: set[str]
    allowed_ids: set[str]
    facts: PortFacts


@dataclass
class _Planned:
    """Что записать для одного подключения с решением auto (и применимого)."""

    connection: Connection
    port: _Port
    rule: RuleSpec
    role: PortRole | None
    mode: str | None
    vlan_ids: list[str] | None  # итоговые записи VLAN; None — набор не меняется
    description: str
    all_vlans: bool = False  # порту ставится «Все VLAN»: хранится только признак, набор — VLAN его устройства


@dataclass
class _Plan:
    items: list[dict[str, Any]] = field(default_factory=list)
    planned: list[_Planned] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)
    hash: str = ""


@dataclass
class _TargetPlan:
    """Разбор одного варианта решения auto: что записать порту либо почему этого сделать нельзя."""

    apply_to: str  # APPLY_TO_SOURCE | APPLY_TO_DESTINATION
    port: _Port
    changes: dict[str, Any]
    warnings: list[str]
    blocked: str | None
    planned: _Planned | None
    # После применения набор VLAN порта всё равно будет отличаться от набора соседа («Все VLAN» у устройств с разными VLAN).
    diverges: bool = False


@dataclass(frozen=True)
class _VlanOutcome:
    """Что получится с набором VLAN целевого порта."""

    resolved_ids: list[str] | None  # записи VLAN для записи; None — набор не меняется
    skipped: list[int]  # номера, которые назначить нельзя: нет у устройства порта
    final_numbers: frozenset[int]  # номера VLAN порта после применения
    diverges: bool  # после применения набор всё равно отличается от набора соседа («Все VLAN» у устройств с разными VLAN)
