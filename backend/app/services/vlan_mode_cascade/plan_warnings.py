"""Предупреждения о последствиях каскада — показываются пользователю ДО применения.

Каждое предупреждение — отдельная функция (plan, change) -> запись или None; порядок показа задаёт _RULES.
Новое предупреждение — новая функция и строка в _RULES.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .collect import _short_list
from .model import _Change, LARGE_CASCADE_PORTS

PlanWarning = dict[str, str]


def _warning(code: str, severity: str, text: str) -> PlanWarning:
    return {"code": code, "severity": severity, "text": text}


def _immediate(plan: dict[str, Any], _: _Change) -> PlanWarning | None:
    totals = plan["totals"]
    if not totals["immediate_ports"]:
        return None
    return _warning(
        "immediate",
        "warning",
        f"Изменения на других устройствах ({totals['immediate_ports']} портов на {totals['immediate_devices']} "
        "устройствах) применяются сразу и не отменяются кнопкой «Отмена» формы; они записываются в журнал аудита.",
    )


def _deferred(plan: dict[str, Any], _: _Change) -> PlanWarning | None:
    count = plan["totals"]["deferred_ports"]
    if not count:
        return None
    return _warning(
        "deferred",
        "info",
        f"Изменения на редактируемом устройстве ({count} портов) попадут в форму и сохранятся только "
        "после нажатия «Сохранить». Если форму не сохранить, режим у соседей уже будет другим, и расхождения появятся "
        "снова.",
    )


def _groups(plan: dict[str, Any], _: _Change) -> PlanWarning | None:
    if not plan["groups"]:
        return None
    listed = _short_list([f"«{g['name']}» ({len(g['ports'])} портов, {g['device_name']})" for g in plan["groups"]])
    return _warning(
        "groups",
        "warning",
        f"Режим порта задаётся группами, поэтому он изменится у всех портов группы, а не только у связанного порта: {listed}.",
    )


def _cascade(_: dict[str, Any], change: _Change) -> PlanWarning | None:
    start_group = change.group_of_port.get(change.start_id)
    start_scope = {change.start_id} | (set(change.loader.members[start_group]) if start_group else set())
    beyond = [p for p in change.changed_ports if p not in start_scope]
    if not beyond:
        return None
    beyond_devices = {change.loader.ports[p].physical_device_id for p in beyond}
    return _warning(
        "cascade",
        "warning",
        "Чтобы на портах соседей не осталось расхождений, режим меняется и у связанных с ними портов: ещё "
        f"{len(beyond)} портов на {len(beyond_devices)} устройствах.",
    )


def _vlans_dropped(plan: dict[str, Any], _: _Change) -> PlanWarning | None:
    dropped = [(owner, vlan) for owner in plan["groups"] + plan["ports"] for vlan in owner["dropped_vlans"]]
    if not dropped:
        return None
    listed = _short_list([f"VLAN {v['vlan_id']} «{v['name']}» ({'группа' if 'ports' in o else 'порт'} «{o['name']}»)" for o, v in dropped])
    return _warning(
        "vlans_dropped",
        "warning",
        "Режим access допускает у порта или группы не более одного VLAN: останется VLAN с наименьшим номером, будут "
        f"сняты {listed}. Это изменит VLAN ID и VLAN Name в отчётах (лист «Организация подключений») и на диаграммах.",
    )


def _trunk(plan: dict[str, Any], _: _Change) -> PlanWarning | None:
    if plan["target_mode"] != "trunk":
        return None
    return _warning(
        "trunk",
        "info",
        "В режиме trunk остаются только уже назначенные VLAN — «все VLAN» автоматически не добавляются. При "
        "необходимости добавьте VLAN в группе или у порта.",
    )


def _inactive(_: dict[str, Any], change: _Change) -> PlanWarning | None:
    if not change.inactive_ports:
        return None
    return _warning(
        "inactive",
        "info",
        f"Неактивные подключения не учитываются: у {len(change.inactive_ports)} изменяемых портов они ведут к портам с другим режимом.",
    )


def _large(plan: dict[str, Any], _: _Change) -> PlanWarning | None:
    count = plan["totals"]["ports"]
    if count <= LARGE_CASCADE_PORTS:
        return None
    return _warning("large", "warning", f"Область изменения большая — {count} портов. Проверьте список перед применением.")


_RULES: tuple[Callable[[dict[str, Any], _Change], PlanWarning | None], ...] = (
    _immediate,
    _deferred,
    _groups,
    _cascade,
    _vlans_dropped,
    _trunk,
    _inactive,
    _large,
)


def plan_warnings(plan: dict[str, Any], change: _Change) -> list[PlanWarning]:
    """Предупреждения для плана; у пустого плана их нет."""
    if plan["empty"]:
        return []
    return [warning for rule in _RULES if (warning := rule(plan, change)) is not None]
