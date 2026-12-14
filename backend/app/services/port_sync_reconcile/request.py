"""Разбор тела запроса: выбор подключений, страница предпросмотра, хеш плана."""

from __future__ import annotations

from typing import Any
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Connection
from ..connection_query import ConnectionQuery, select_connection_ids
from ..port_config import PortConfigStatus
from .loading import _chunks
from . import model
from .model import _Planned, MAX_CONNECTION_IDS


def _selected_connections(session: Session, connection_ids: Any) -> tuple[list[Connection], bool]:
    """(подключения, явный ли список). Без списка — все активные подключения с неодобренным расхождением."""
    if connection_ids is None:
        ids = select_connection_ids(session, ConnectionQuery(is_active=True, status=PortConfigStatus.MISMATCH))
        explicit = False
    else:
        if not isinstance(connection_ids, list) or not connection_ids or not all(isinstance(i, str) and i for i in connection_ids):
            raise HTTPException(422, "Поле connection_ids должно быть непустым массивом идентификаторов подключений")
        if len(connection_ids) > MAX_CONNECTION_IDS:
            raise HTTPException(422, f"За один запрос можно обработать не более {MAX_CONNECTION_IDS} подключений")
        ids = list(dict.fromkeys(connection_ids))
        explicit = True
    found: dict[str, Connection] = {}
    for chunk in _chunks(ids):
        for connection in session.scalars(select(Connection).where(Connection.id.in_(chunk))).all():
            found[connection.id] = connection
    missing = [i for i in ids if i not in found]
    if missing and explicit:
        raise HTTPException(404, f"Подключение не найдено: {missing[0]}")
    return [found[i] for i in ids if i in found], explicit


def _skip_reason(status: PortConfigStatus, connection: Connection) -> str:
    if connection.is_active is False:
        return "Подключение неактивно — оно не участвует в сверке"
    if status is PortConfigStatus.APPROVED:
        return "Расхождение одобрено — согласование его не меняет"
    return "Расхождения нет"


def _parse_scope(payload: Any) -> tuple[Any, str | None]:
    if not isinstance(payload, dict):
        raise HTTPException(422, "Тело запроса должно быть объектом")
    rule_id = payload.get("rule_id")
    if rule_id is not None and (not isinstance(rule_id, str) or not rule_id):
        raise HTTPException(422, "Поле rule_id должно быть идентификатором правила")
    return payload.get("connection_ids"), rule_id


def _int_field(payload: dict[str, Any], key: str, default: int, *, minimum: int, maximum: int | None = None) -> int:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum or (maximum is not None and value > maximum):
        bound = f" от {minimum} до {maximum}" if maximum is not None else f" не меньше {minimum}"
        raise HTTPException(422, f"Поле {key} должно быть целым числом{bound}")
    return value


def _parse_page(payload: dict[str, Any]) -> tuple[int, int, str | None]:
    """(offset, limit, plan_hash). plan_hash — хеш плана, страницы которого запрашиваются (из ответа
    предпросмотра): по нему страница берётся из кэша. Без него план считается заново."""
    offset = _int_field(payload, "offset", 0, minimum=0)
    limit = _int_field(payload, "limit", model.MAX_PREVIEW_ITEMS, minimum=1, maximum=model.MAX_PREVIEW_ITEMS)
    plan_hash = payload.get("plan_hash")
    if plan_hash is not None and (not isinstance(plan_hash, str) or not plan_hash):
        raise HTTPException(422, "Поле plan_hash должно быть хешем плана из предпросмотра")
    return offset, limit, plan_hash


def _plan_hash(planned: list[_Planned]) -> str:
    effects = [
        [
            p.connection.id,
            p.port.iface.id,
            p.role.value if p.role else None,
            p.mode,
            sorted(p.vlan_ids) if p.vlan_ids is not None else None,
            p.rule.id or p.rule.code,
        ]
        for p in planned
    ]
    return hashlib.sha256(json.dumps(effects, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
