"""Применение каскада (шаг 2): проверка хеша плана, запись портов и групп одной транзакцией, аудит."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...constants import AuditAction
from ...models import DeviceInterface, InterfaceGroup, InterfaceGroupVLAN, InterfaceVLAN
from ..crud import audit
from ..device_label import device_label
from ..port_edit import PreparedPortChange, write_port_change
from ..serialization import enrich_interfaces
from .collect import _short_list
from .model import _Change, _Edited
from .parse import parse_cascade_edited, parse_cascade_mode
from .preview import _compute, _prepare_port
from ..db_locks import lock_for_write


def _write_port(port: DeviceInterface, target: str, keep: list[str], session: Session) -> None:
    port.vlan_mode = target
    # Каскад меняет режим, а при смене режима «Все VLAN» не сохраняется (в access его нет, а из access порт приходит без
    # него): порт получает явный набор keep — у порта с признаком он вычислен из VLAN устройства (services/port_vlans.py).
    port.all_vlans = False
    session.flush()
    links = session.scalars(select(InterfaceVLAN).where(InterfaceVLAN.interface_id == port.id)).all()
    kept: set[str] = set()
    for link in links:
        if link.vlan_id in keep and link.vlan_id not in kept:
            link.mode = target
            kept.add(link.vlan_id)
        else:
            session.delete(link)
    for vlan_id in keep:
        if vlan_id not in kept:
            session.add(InterfaceVLAN(interface_id=port.id, vlan_id=vlan_id, mode=target))


def _audit_text(plan: dict[str, Any], device_id: str, start_label: str) -> str:
    groups = [g for g in plan["groups"] if g["device_id"] == device_id and not g["deferred"]]
    ports = [p for p in plan["ports"] if p["device_id"] == device_id and not p["deferred"]]
    parts = [f"Каскадная смена режима порта → {plan['target_mode']} (инициатор: {start_label})"]
    if groups:
        parts.append("группы: " + _short_list([f"«{g['name']}» ({len(g['ports'])} портов)" for g in groups]))
    if ports:
        parts.append("порты: " + _short_list([p["name"] for p in ports]))
    dropped = [f"VLAN {v['vlan_id']} у «{x['name']}»" for x in groups + ports for v in x["dropped_vlans"]]
    if dropped:
        parts.append("сняты " + _short_list(dropped))
    return "; ".join(parts)


def _parse_apply_request(payload: Any) -> tuple[str, _Edited]:
    """Проверки тела запроса применения — до любых обращений к БД. Порядок: объект → mode → edited → confirm."""
    if not isinstance(payload, dict):
        raise HTTPException(422, "Тело запроса должно быть объектом")
    mode, edited = parse_cascade_mode(payload.get("mode")), parse_cascade_edited(payload.get("edited"))
    if payload.get("confirm") is not True:
        raise HTTPException(422, "Применение требует подтверждения: confirm = true")
    return mode, edited


def _apply_empty_plan(plan: dict[str, Any], prepared: PreparedPortChange | None, session: Session) -> dict[str, Any]:
    """Режим уже целевой — каскаду нечего менять, но роль и VLAN из запроса всё равно записываются."""
    wrote = prepared is not None and write_port_change(prepared, session)
    if wrote:
        session.commit()
    return {
        "plan": plan,
        "applied": {"ports": 0, "groups": 0, "devices": 0},
        "interfaces": enrich_interfaces([prepared.iface], session) if wrote and prepared else [],
        "port_written": wrote,
    }


def _write_group(group: InterfaceGroup, target: str, keep: list[str], session: Session) -> None:
    group.vlan_mode = target
    group.all_vlans = False  # при смене режима «Все VLAN» группы не сохраняется (см. _write_port)
    have: set[str] = set()
    for row in session.scalars(select(InterfaceGroupVLAN).where(InterfaceGroupVLAN.group_id == group.id)).all():
        if row.vlan_id not in keep or row.vlan_id in have:
            session.delete(row)
        else:
            have.add(row.vlan_id)
    # У группы с «Все VLAN» строк не было — явный набор после смены режима записывается заново.
    for vlan_id in keep:
        if vlan_id not in have:
            session.add(InterfaceGroupVLAN(group_id=group.id, vlan_id=vlan_id))


def _write_plan(change: _Change, session: Session) -> list[DeviceInterface]:
    """Записывает группы и одиночные порты плана, кроме отложенных (устройство с открытой формой).
    Возвращает записанные порты: сначала порты групп, затем одиночные."""
    plan, loader, mode = change.plan, change.loader, change.target
    written_ports: list[DeviceInterface] = []
    for g in plan["groups"]:
        if g["deferred"]:
            continue
        keep = [v["id"] for v in g["vlans_after"]]
        _write_group(loader.groups[g["id"]], mode, keep, session)
        for member in g["ports"]:
            port = loader.ports[member["id"]]
            _write_port(port, mode, keep, session)
            written_ports.append(port)
    for p in plan["ports"]:
        if p["deferred"]:
            continue
        port = loader.ports[p["id"]]
        _write_port(port, mode, [v["id"] for v in p["vlans_after"]], session)
        written_ports.append(port)
    return written_ports


def _audit_cascade(change: _Change, session: Session) -> None:
    """По записи аудита на каждое устройство, которое записано сейчас (отложенные пишет форма)."""
    plan, loader = change.plan, change.loader
    start = loader.ports[change.start_id]
    start_label = f"порт «{change.edited.port_name(start)}» устройства «{device_label(change.devices.get(start.physical_device_id))}»"
    for device in plan["devices"]:
        if not device["deferred"]:
            audit(session, "interfaces", device["id"], AuditAction.UPDATE, _audit_text(plan, device["id"], start_label))


def apply_vlan_mode_cascade(interface_id: str, payload: dict[str, Any], session: Session) -> dict[str, Any]:
    """Применяет план к данным (кроме редактируемого устройства — его порты и группы клиент вносит
    в черновик формы). Одна транзакция: либо записано всё, либо ничего.

    payload: {mode, edited?, port?, plan_hash, confirm: true} — mode, edited и port те же, что при предпросмотре.
    Без confirm=true — 422; если план при применении отличается от показанного при предпросмотре
    (hash) — 409."""
    mode, edited = _parse_apply_request(payload)
    lock_for_write(session)
    change = _compute(interface_id, mode, edited, session)
    plan = change.plan
    # Вся проверка роли и VLAN — до первой записи: ошибка не оставляет половину операции.
    prepared = _prepare_port(interface_id, payload, mode, session)
    if plan["empty"]:
        return _apply_empty_plan(plan, prepared, session)
    if payload.get("plan_hash") != plan["hash"]:
        raise HTTPException(409, "Данные изменились после предпросмотра — повторите операцию и проверьте новый план")
    written_ports = _write_plan(change, session)
    _audit_cascade(change, session)
    applied = {
        "ports": len(written_ports),
        "groups": sum(1 for g in plan["groups"] if not g["deferred"]),
        "devices": plan["totals"]["immediate_devices"],
    }
    # Роль и VLAN порта-инициатора — после каскада, в той же транзакции: набор записывается точно как в запросе
    # (каскад мог урезать его до одного VLAN в access — проверка под целевой режим это учла).
    wrote = prepared is not None and write_port_change(prepared, session, context=f" (вместе со сменой режима → {mode})")
    if wrote and prepared and all(p.id != prepared.iface.id for p in written_ports):
        written_ports.append(prepared.iface)
    session.commit()
    return {"plan": plan, "applied": applied, "interfaces": enrich_interfaces(written_ports, session), "port_written": wrote}
