"""Построение плана по подключениям: описание порта, изменения роли/режима/VLAN, предупреждения, итоговое решение по паре."""

from __future__ import annotations

from typing import Any

from ...models import Connection, VLAN
from ..device_label import device_label
from ..port_config import PORT_ROLE_LABELS, PortRole
from ..port_sync_rules import APPLY_TO_SOURCE, Changes, Decision, Option, RuleSpec
from .model import _Planned, _Port, _TargetPlan, _VlanOutcome
from .reasons import _blocked_reason, _resolve_target_vlans


def _vlan_numbers(ids: set[str] | list[str], vlans: dict[str, VLAN]) -> list[int]:
    return sorted({vlans[v].vlan_id for v in ids if v in vlans})


def _port_view(port: _Port | None, interface_id: str) -> dict[str, Any]:
    if port is None:
        return {"interface_id": interface_id, "name": "", "device_id": None, "device_name": "", "role": None, "mode": None, "vlans": []}
    device = port.device
    return {
        "interface_id": port.iface.id,
        "name": port.iface.name,
        "device_id": port.iface.physical_device_id,
        "device_name": device_label(device),
        "role": port.facts.role.value,
        "mode": port.facts.mode,
        "vlans": sorted(port.facts.vlans),
    }


def _raw_changes(changes: Changes) -> dict[str, Any]:
    """Изменения как есть, на уровне номеров VLAN (для вариантов ручного решения)."""
    raw: dict[str, Any] = {
        "role": changes.role.value if changes.role else None,
        "mode": changes.mode,
        "vlans": sorted(changes.vlans) if changes.vlans is not None else None,
    }
    if changes.all_vlans:
        raw["all_vlans"] = True  # «Все VLAN» устройства порта — номера определит устройство
    return raw


def _describe(
    role: tuple[str, str] | None, mode: tuple[str, str] | None, vlans: tuple[list[int], list[int]] | None, *, all_vlans: bool = False
) -> str:
    parts = []
    if role:
        parts.append(f"роль {PORT_ROLE_LABELS[PortRole(role[0])]} → {PORT_ROLE_LABELS[PortRole(role[1])]}")
    if mode:
        parts.append(f"режим {mode[0]} → {mode[1]}")
    if vlans:
        before = ", ".join(map(str, vlans[0])) or "нет"
        after = ", ".join(map(str, vlans[1])) or "нет"
        parts.append(f"VLAN {before} → все VLAN устройства: {after}" if all_vlans else f"VLAN {before} → {after}")
    return "; ".join(parts)


def _change_pairs(
    target: _Port, changes: Changes, outcome: _VlanOutcome
) -> tuple[tuple[str, str] | None, tuple[str, str] | None, tuple[list[int], list[int]] | None]:
    """Пары «было → станет» по роли, режиму и набору VLAN; None — грань не меняется."""
    role_pair = (target.facts.role.value, changes.role.value) if changes.role else None
    mode_pair = (target.facts.mode, changes.mode) if changes.mode else None
    vlan_pair = (sorted(target.facts.vlans), sorted(outcome.final_numbers)) if outcome.resolved_ids is not None else None
    return role_pair, mode_pair, vlan_pair


def _changes_view(target: _Port, role_pair, mode_pair, vlan_pair, skipped: list[int]) -> dict[str, Any]:
    """Что покажет предпросмотр. Пропущенные VLAN показываются, даже если набор порта не меняется."""
    current = sorted(target.facts.vlans)
    if vlan_pair:
        vlans_view = {"from": vlan_pair[0], "to": vlan_pair[1], "skipped": skipped}
    else:
        vlans_view = {"from": current, "to": current, "skipped": skipped} if skipped else None
    return {
        "role": {"from": role_pair[0], "to": role_pair[1]} if role_pair else None,
        "mode": {"from": mode_pair[0], "to": mode_pair[1]} if mode_pair else None,
        "vlans": vlans_view,
    }


def _plan_warnings(changes: Changes, outcome: _VlanOutcome, source: _Port) -> list[str]:
    """Предупреждения применимого изменения (у заблокированного их нет)."""
    warnings: list[str] = []
    if outcome.skipped:
        warnings.append("Не назначены VLAN, которых нет у устройства порта: " + ", ".join(map(str, outcome.skipped)))
    extra = sorted(outcome.final_numbers - source.facts.vlans) if changes.all_vlans else []
    if extra:
        warnings.append("Порту назначаются все VLAN его устройства; у соседнего порта нет VLAN: " + ", ".join(map(str, extra)))
    return warnings


def _plan_target(
    option: Option, rule: RuleSpec, connection: Connection, ports: dict[str, _Port], vlans: dict[str, VLAN], claimed: set[str]
) -> _TargetPlan:
    """Сопоставляет VLAN целевого порта и проверяет запреты. `claimed` только читает — порты, занятые
    этим планом, помечает вызывающий, когда решит, что подключение применяется."""
    target_id = connection.source_interface_id if option.apply_to == APPLY_TO_SOURCE else connection.destination_interface_id
    source_id = connection.destination_interface_id if option.apply_to == APPLY_TO_SOURCE else connection.source_interface_id
    target, source = ports[target_id], ports[source_id]
    changes = option.changes

    outcome = _resolve_target_vlans(changes, target, source, vlans)
    blocked = _blocked_reason(changes, target, target_id, outcome, claimed)
    role_pair, mode_pair, vlan_pair = _change_pairs(target, changes, outcome)
    view = _changes_view(target, role_pair, mode_pair, vlan_pair, outcome.skipped)
    warnings = [] if blocked else _plan_warnings(changes, outcome, source)
    description = _describe(role_pair, mode_pair, vlan_pair, all_vlans=changes.all_vlans)
    planned = (
        None
        if blocked
        else _Planned(connection, target, rule, changes.role, changes.mode, outcome.resolved_ids, description, all_vlans=changes.all_vlans)
    )
    return _TargetPlan(option.apply_to, target, view, warnings, blocked, planned, outcome.diverges)


def _port_label(port: _Port) -> str:
    device = device_label(port.device)
    return f"«{port.iface.name}» ({device})" if device else f"«{port.iface.name}»"


def _skipped_vlans(part: _TargetPlan) -> list[int]:
    vlans = part.changes.get("vlans")
    return vlans["skipped"] if vlans else []


def _prefixed(part: _TargetPlan, text: str, several: bool) -> str:
    """У пары портов (симметричное правило) текст относится к конкретному порту — его подпись пишется в начале."""
    return f"Порт {_port_label(part.port)}: {text}" if several else text


def _is_partial(parts: list[_TargetPlan], ready: list[_TargetPlan]) -> bool:
    """Применимо, но расхождение останется: порт из пары не меняется или часть VLAN ему назначить нельзя."""
    return bool(ready) and (len(ready) < len(parts) or any(_skipped_vlans(part) or part.diverges for part in ready))


def _decision_item(parts: list[_TargetPlan], ready: list[_TargetPlan]) -> dict[str, Any]:
    several = len(parts) > 1
    item: dict[str, Any] = {
        "outcome": "auto" if ready else "blocked",
        "partial": _is_partial(parts, ready),
        "target": "both" if several else parts[0].apply_to,
        "changes": None if several else parts[0].changes,
        "targets": [{"target": p.apply_to, "changes": p.changes, "blocked": p.blocked} for p in parts],
        "warnings": [_prefixed(p, w, several) for p in parts for w in p.warnings],
    }
    if not ready:
        item["reason"] = "; ".join(_prefixed(p, str(p.blocked), several) for p in parts)
    return item


def _apply_decision(
    decision: Decision, connection: Connection, ports: dict[str, _Port], vlans: dict[str, VLAN], claimed: set[str]
) -> tuple[dict[str, Any], list[_Planned]]:
    """Превращает решение auto в запись плана и список изменений портов (пустой — применять нечего).

    Обычно целевой порт один. У симметричного правила (политика VLAN «объединить») портов два, и они
    независимы: порт, которому изменение запрещено (группа, нет VLAN у устройства, занят другим
    подключением), в плане остаётся с причиной, а второй порт всё равно получает своё — объединение
    VLAN ничего не снимает, поэтому частичное применение расхождение не ухудшает. Подключение
    блокируется, только если не изменяется ни один порт."""
    parts = [_plan_target(option, decision.rule, connection, ports, vlans, claimed) for option in decision.options]
    ready = [part for part in parts if part.planned]
    item = _decision_item(parts, ready)
    if not ready:
        return item, []
    claimed.update(part.port.iface.id for part in ready)
    return item, [part.planned for part in ready if part.planned]
