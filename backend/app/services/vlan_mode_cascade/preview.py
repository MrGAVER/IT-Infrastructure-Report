"""Расчёт каскада и предпросмотр (шаг 1 двухшагового протокола): расчёт области, проверка правки порта под целевой режим."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ...models import DeviceInterface
from ..port_edit import parse_port_change, prepare_port_change, PreparedPortChange
from .collect import _collect_area, _load_details
from .model import _Change, _Edited, _Loader
from .parse import parse_cascade_edited, parse_cascade_mode
from .plan import _build_plan


def _compute(start_id: str, mode: str, edited: _Edited, session: Session) -> _Change:
    loader = _Loader(session)
    loader.load_ports([start_id])
    if start_id not in loader.ports:
        raise HTTPException(404, "Порт не найден")
    changed_ports, changed_groups = _collect_area(loader, edited, start_id, mode)
    change = _Change(
        target=mode, start_id=start_id, edited=edited, loader=loader, changed_ports=changed_ports, changed_groups=changed_groups
    )
    if changed_ports:
        _load_details(change)
    change.plan = _build_plan(change)
    return change


def preview_vlan_mode_cascade(interface_id: str, payload: dict[str, Any], session: Session) -> dict[str, Any]:
    """План смены режима порта и всех зависимых портов — ничего не записывает.

    payload: {mode, edited?, port?} — edited: устройство с открытой формой и режимы его портов/групп в черновике;
    port: {role?, vlan_ids?} — роль и набор VLAN порта-инициатора, проверяются под целевой режим (ничего не пишет)."""
    if not isinstance(payload, dict):
        raise HTTPException(422, "Тело запроса должно быть объектом")
    mode = parse_cascade_mode(payload.get("mode"))
    plan = _compute(interface_id, mode, parse_cascade_edited(payload.get("edited")), session).plan
    _prepare_port(interface_id, payload, mode, session)  # ошибка в роли/VLAN видна до подтверждения каскада
    return plan


def _prepare_port(interface_id: str, payload: dict[str, Any], mode: str, session: Session) -> PreparedPortChange | None:
    """Проверка `port` из тела (роль и набор VLAN порта-инициатора) под целевой режим — ничего не пишет.
    None — `port` не передан."""
    raw = payload.get("port")
    if raw is None:
        return None
    if payload.get("edited") is not None:
        raise HTTPException(422, "Поле port не сочетается с edited: порты устройства с открытой формой сохраняются вместе с формой")
    change, _ = parse_port_change(raw)
    iface = session.get(DeviceInterface, interface_id)
    if iface is None:
        raise HTTPException(404, "Порт не найден")
    return prepare_port_change(iface, mode, change, session)
