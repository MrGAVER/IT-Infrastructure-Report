"""Решение «что менять и почему нельзя»: какие VLAN переносятся на порт и список причин блокировки подключения."""

from __future__ import annotations

from ...models import VLAN
from ..port_sync_rules import Changes
from .model import _Port, _VlanOutcome


def _resolve_vlans(wanted: frozenset[int], target: _Port, source: _Port, vlans: dict[str, VLAN]) -> tuple[list[str], list[int]]:
    """Записи VLAN целевого порта с нужными номерами и номера, которые ему назначить нельзя (нет у
    его устройства). Из нескольких записей с одним номером берётся уже назначенная порту, затем та же
    запись, что у источника, затем с наименьшим id — результат не зависит от порядка выборки."""
    pool = target.allowed_ids | target.vlan_ids
    by_number: dict[int, list[str]] = {}
    for vlan_id in pool:
        if vlan_id in vlans:
            by_number.setdefault(vlans[vlan_id].vlan_id, []).append(vlan_id)
    resolved: list[str] = []
    skipped: list[int] = []
    for number in sorted(wanted):
        candidates = by_number.get(number, [])
        if not candidates:
            skipped.append(number)
            continue
        candidates.sort(key=lambda v: (v not in target.vlan_ids, v not in source.vlan_ids, v))
        resolved.append(candidates[0])
    return resolved, skipped


def _resolve_target_vlans(changes: Changes, target: _Port, source: _Port, vlans: dict[str, VLAN]) -> _VlanOutcome:
    resolved_ids: list[str] | None = None
    skipped: list[int] = []
    final_numbers = target.facts.vlans
    diverges = False
    if changes.vlans is not None:
        resolved_ids, skipped = _resolve_vlans(changes.vlans, target, source, vlans)
        final_numbers = frozenset(vlans[v].vlan_id for v in resolved_ids)
        if final_numbers == target.facts.vlans:
            resolved_ids = None  # из доступных устройству VLAN менять нечего
    elif changes.all_vlans:
        # «Все VLAN»: порту ставится признак (хранится только он), набор — все VLAN, доступные устройству порта. Записи
        # берутся по id, а не по номерам. Запись нужна, если признака ещё нет — даже когда те же VLAN выбраны вручную.
        everything = target.allowed_ids
        if everything and (everything != target.vlan_ids or not target.facts.all_vlans):
            resolved_ids = sorted(everything)
            final_numbers = frozenset(vlans[v].vlan_id for v in resolved_ids if v in vlans)
        skipped = sorted(source.facts.vlans - final_numbers)  # VLAN соседа, которых нет у устройства порта
        diverges = final_numbers != source.facts.vlans
    return _VlanOutcome(resolved_ids, skipped, final_numbers, diverges)


def _reason_violation(changes: Changes, target: _Port, target_id: str, outcome: _VlanOutcome, claimed: set[str]) -> str | None:
    return changes.violation or None


def _reason_group(changes: Changes, target: _Port, target_id: str, outcome: _VlanOutcome, claimed: set[str]) -> str | None:
    touches_vlans = changes.mode is not None or changes.vlans is not None or changes.all_vlans
    if touches_vlans and target.group is not None and target.group.vlan_mode:
        return f"Порт входит в группу «{target.group.name}», которая задаёт режим и VLAN, — измените группу"
    return None


def _reason_nothing_to_assign(changes: Changes, target: _Port, target_id: str, outcome: _VlanOutcome, claimed: set[str]) -> str | None:
    only_vlans = (
        (changes.vlans is not None or changes.all_vlans) and outcome.resolved_ids is None and changes.role is None and changes.mode is None
    )
    if not only_vlans:
        return None
    if outcome.skipped:
        return "Ни один из VLAN соседнего порта не доступен устройству этого порта — добавьте их в «VLAN устройства»"
    return (
        "У устройства этого порта нет VLAN, которые можно назначить, — добавьте их в «VLAN устройства»"
        if changes.all_vlans
        else "Изменений нет"
    )


def _reason_access_limit(changes: Changes, target: _Port, target_id: str, outcome: _VlanOutcome, claimed: set[str]) -> str | None:
    if (changes.mode or target.facts.mode) == "access" and len(outcome.final_numbers) > 1:
        return "В режиме access у порта может быть не более одного VLAN"
    return None


def _reason_claimed(changes: Changes, target: _Port, target_id: str, outcome: _VlanOutcome, claimed: set[str]) -> str | None:
    return "Порт уже изменяется другим подключением этого же плана" if target_id in claimed else None


# Порядок проверок — часть поведения: при нескольких причинах пользователь видит первую.
_BLOCK_CHECKS = (_reason_violation, _reason_group, _reason_nothing_to_assign, _reason_access_limit, _reason_claimed)


def _blocked_reason(changes: Changes, target: _Port, target_id: str, outcome: _VlanOutcome, claimed: set[str]) -> str | None:
    """Первая причина, по которой изменение применить нельзя, либо None (закреплено tests/test_plan_target_behaviour.py)."""
    for check in _BLOCK_CHECKS:
        reason = check(changes, target, target_id, outcome, claimed)
        if reason:
            return reason
    return None
