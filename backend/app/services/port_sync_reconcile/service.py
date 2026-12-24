"""Расчёт плана и два шага протокола: предпросмотр и применение согласования портов."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...constants import AuditAction
from ..crud import audit
from ..port_config import evaluate_port_config, PortConfig, PortConfigStatus
from ..port_sync_plan_cache import CachedPlan, plan_cache, scope_key
from ..port_sync_rules import decide, Outcome
from ..port_sync_store import rules_for_reconcile
from ..port_writes import load_vlan_links, write_port_roles, write_port_vlans
from .loading import _load_ports, _lock_interfaces
from . import model
from .model import _OUTCOME_ORDER, _Plan
from .plan import _apply_decision, _port_view, _raw_changes
from .request import _parse_page, _parse_scope, _plan_hash, _selected_connections, _skip_reason
from ..db_locks import lock_for_write


def _compute(session: Session, connection_ids: Any, rule_id: str | None, *, lock_ports: bool = False) -> _Plan:
    """Считает план. lock_ports=True (применение) блокирует порты плана ДО их чтения — план строится из актуального состояния."""
    rules = rules_for_reconcile(session, rule_id)
    connections, explicit = _selected_connections(session, connection_ids)
    interface_ids = [i for c in connections for i in (c.source_interface_id, c.destination_interface_id)]
    if lock_ports:
        _lock_interfaces(session, interface_ids)
    ports, vlans = _load_ports(session, interface_ids)
    plan = _Plan()
    claimed: set[str] = set()
    counts = {key: 0 for key in _OUTCOME_ORDER}
    for connection in connections:
        src, dst = ports.get(connection.source_interface_id), ports.get(connection.destination_interface_id)
        item: dict[str, Any] = {
            "connection_id": connection.id,
            "source": _port_view(src, connection.source_interface_id),
            "destination": _port_view(dst, connection.destination_interface_id),
            "rule": None,
            "target": None,
            "changes": None,
            "options": [],
            "warnings": [],
            "reason": None,
            "partial": False,
        }
        if src is None or dst is None:
            item.update(outcome="skipped", reason="У подключения отсутствует один из портов")
        else:
            status = evaluate_port_config(
                PortConfig(src.facts.role, src.facts.mode, src.facts.vlans),
                PortConfig(dst.facts.role, dst.facts.mode, dst.facts.vlans),
                connection.port_config_approved_signature,
                is_active=connection.is_active is not False,
            )
            if status is not PortConfigStatus.MISMATCH:
                item.update(outcome="skipped", reason=_skip_reason(status, connection))
            else:
                decision = decide(rules, src.facts, dst.facts)
                if decision.rule is not None:
                    item["rule"] = {
                        "id": decision.rule.id,
                        "code": decision.rule.code,
                        "name": decision.rule.name,
                        "action": decision.rule.action,
                    }
                if decision.outcome is Outcome.AUTO:
                    result, planned = _apply_decision(decision, connection, ports, vlans, claimed)
                    item.update(result)
                    plan.planned.extend(planned)
                else:
                    item["outcome"] = decision.outcome.value
                    item["reason"] = decision.note
                    item["options"] = [{"target": o.apply_to, "changes": _raw_changes(o.changes)} for o in decision.options]
        counts[item["outcome"]] += 1
        plan.items.append(item)

    shown = [i for i in plan.items if explicit or rule_id is None or i["outcome"] not in ("none", "skipped")]
    shown.sort(key=lambda i: _OUTCOME_ORDER[i["outcome"]])
    plan.summary = {
        "connections": len(connections),
        "applicable": len(plan.planned),
        "shown": min(len(shown), model.MAX_PREVIEW_ITEMS),
        "total_items": len(shown),
        **counts,
        # Считается по всем подключениям плана, а не только по показанным (items обрезаются).
        "partial": sum(1 for i in plan.items if i["partial"]),
    }
    plan.items = shown  # все элементы к показу; на страницы их режет preview_reconcile
    plan.hash = _plan_hash(plan.planned)
    return plan


def preview_reconcile(payload: Any, session: Session) -> dict[str, Any]:
    """План согласования — ничего не записывает. Отдаёт одну страницу его элементов.

    payload: {connection_ids?, rule_id?, offset?, limit?, plan_hash?}. Без connection_ids — все активные
    подключения с неодобренным расхождением; с rule_id проверяется только это правило (даже отключённое —
    чтобы посмотреть, что оно сделает, до включения). offset/limit — страница (по умолчанию первые
    MAX_PREVIEW_ITEMS элементов). plan_hash — хеш плана из ответа на первую страницу: страница берётся из
    кэша без пересчёта, а если кэша нет и план изменился — 409.

    Ответ: {items, summary, plan_hash, page: {offset, limit, total, has_more}}. summary и plan_hash — по
    всему плану; summary.shown — число элементов в ЭТОМ ответе."""
    connection_ids, rule_id = _parse_scope(payload)
    offset, limit, expected_hash = _parse_page(payload)
    scope = scope_key(connection_ids, rule_id)

    cached = plan_cache.get(scope, expected_hash) if expected_hash is not None else None
    if cached is not None:
        plan_hash = expected_hash
    else:
        plan = _compute(session, connection_ids, rule_id)
        if expected_hash is not None and plan.hash != expected_hash:
            raise HTTPException(409, "План изменился после того, как был показан, — обновите предпросмотр")
        cached = CachedPlan(items=tuple(plan.items), summary=plan.summary)
        plan_hash = plan.hash
        plan_cache.put(scope, plan_hash, cached)

    page = list(cached.items[offset : offset + limit])
    return {
        "items": page,
        "summary": {**cached.summary, "shown": len(page)},
        "plan_hash": plan_hash,
        "page": {"offset": offset, "limit": limit, "total": len(cached.items), "has_more": offset + len(page) < len(cached.items)},
    }


def apply_reconcile(payload: Any, session: Session) -> dict[str, Any]:
    """Применяет план: изменения получают только порты решений auto, которые не заблокированы. Одна
    транзакция — записано всё или ничего.

    payload: {connection_ids?, rule_id?, plan_hash, confirm: true} — условия те же, что при предпросмотре.
    Без confirm=true — 422; если план при применении отличается от показанного (hash) — 409.

    Параллельные правки. Строки портов плана блокируются (SELECT ... FOR UPDATE) до расчёта, поэтому правка порта,
    сохранённая другим пользователем раньше, попадает в расчёт и меняет hash (409), а правка, начатая позже, ждёт
    commit применения. Блокируется только то, что есть в плане: порты других подключений не затрагиваются. Строка
    порта защищена от одновременной записи и от добавления к ней связей (внешний ключ); одновременное УДАЛЕНИЕ связей
    порта (запись, не трогающая строку порта) блокировка не останавливает: сохранённое уже после расчёта плана, оно
    применением не учитывается."""
    connection_ids, rule_id = _parse_scope(payload)
    if payload.get("confirm") is not True:
        raise HTTPException(422, "Применение требует подтверждения: confirm = true")
    lock_for_write(session)
    plan = _compute(session, connection_ids, rule_id, lock_ports=True)
    if not plan.planned:
        return {"applied": {"ports": 0, "connections": 0}, "connection_ids": [], "summary": plan.summary}
    if payload.get("plan_hash") != plan.hash:
        raise HTTPException(409, "Данные изменились после предпросмотра — повторите операцию и проверьте новый план")
    # Запись пакетная: связи порт–VLAN и IP-адреса читаются/обновляются порциями, а не запросом на порт, —
    # иначе применение плана на тысячи портов занимало минуты (см. services/port_writes.py).
    write_port_roles([(p.port.iface, p.role) for p in plan.planned if p.role is not None], session)
    vlan_writes = [p for p in plan.planned if p.mode is not None or p.vlan_ids is not None]
    links = load_vlan_links([p.port.iface.id for p in vlan_writes], session)
    for planned in vlan_writes:
        port = planned.port.iface
        keep = planned.vlan_ids if planned.vlan_ids is not None else list(planned.port.vlan_ids)
        # «Все VLAN» пишется как признак (связи порта снимаются); явный набор — без признака (см. write_port_vlans).
        write_port_vlans(port, planned.mode or planned.port.facts.mode, keep, session, links=links[port.id], all_vlans=planned.all_vlans)
    for planned in plan.planned:
        port = planned.port.iface
        audit(
            session,
            "interfaces",
            port.id,
            AuditAction.UPDATE,
            f"Согласование порта «{port.name}» по правилу «{planned.rule.name}»: {planned.description}",
        )
    session.commit()
    plan_cache.clear()  # данные изменились — снимки планов в кэше больше не соответствуют действительности
    connection_ids_applied = list(dict.fromkeys(p.connection.id for p in plan.planned))
    return {
        "applied": {"ports": len(plan.planned), "connections": len(connection_ids_applied)},
        "connection_ids": connection_ids_applied,
        "summary": plan.summary,
    }
