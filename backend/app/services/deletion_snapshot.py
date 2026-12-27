"""Снимок всего, что затрагивает каскадное удаление записи (устройства, информационной системы).

Из одного набора строк получаются две вещи:
* отпечаток для предпросмотра — если пока окно открыто изменилось что угодно из удаляемого или отвязываемого, удаление отклоняется (409);
* снимок для журнала аудита — что именно удалено, со всеми колонками и названиями связанных записей.

Набор строится по внешним ключам моделей, а не перечислением таблиц: новая вложенная таблица попадает в снимок сама.
Пример: snapshot = collect_snapshot(device, session)
        ensure_unchanged(snapshot, plan_token)
        text = pack_snapshot(device, snapshot, session)  # до удаления: потом названия связанных записей не прочитать
"""

from __future__ import annotations

import base64
import hashlib
import json
import zlib
from collections.abc import Iterable
from itertools import chain
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Table
from sqlalchemy.orm import Session

from ..constants import ErrorCode
from ..models import Base, DeployedSoftware, IPAddress, OpenPort
from .crud.audit_log import _SECRET_KEY
from .integrity import SOURCE_TYPE_BY_MODEL

_CHUNK = 500  # значений в одном IN: старые SQLite принимают не больше 999 параметров
# (таблица, колонка): ссылки самостоятельных записей — они не удаляются вместе с той, на которую ссылаются.
_INDEPENDENT_LINKS = frozenset(
    {
        ("virtual_machines", "physical_device_id"),
        ("containers", "physical_device_id"),
        ("vlan_domains", "source_device_id"),
        ("crypto_protection_means", "physical_device_id"),
        ("device_interfaces", "group_id"),  # порт принадлежит устройству, а не группе портов
        ("containers", "virtual_machine_id"),
        ("vlans", "domain_id"),
        ("physical_devices", "device_type_id"),
        ("device_models", "device_type_id"),
    }
)
# Владелец задан парой owner_type/owner_id без внешнего ключа.
POLYMORPHIC_TABLES: tuple[Table, ...] = (IPAddress.__table__, OpenPort.__table__, DeployedSoftware.__table__)  # type: ignore[assignment]
_NAME_COLUMNS = ("name", "system_name", "serial_number", "protocol_type", "port", "vlan_id")
_PACKED = "z:"  # префикс сжатого снимка; без него — обычный JSON
# Таблицы, чьи строки бывают владельцами по паре owner_type/owner_id.
OWNING_TABLE_NAMES = (
    "physical_devices",
    "device_interfaces",
    "device_subinterfaces",
    "interface_group_subinterfaces",
    "information_system_sources",
    "virtual_machines",
    "containers",
)
# Вид размещения ИС → таблица владельца.
OWNER_TABLES: dict[str, Table] = {source_type: model.__table__ for model, source_type in SOURCE_TYPE_BY_MODEL.items()}  # type: ignore[misc]
_STALE_MESSAGE = "Данные изменились, пока окно было открыто. Список обновлён — проверьте его и подтвердите удаление ещё раз."

_Rows = dict[str, dict[str, Any]]  # id → заполненные колонки


def _select_rows(session: Session, table: Table, column: str, values: Iterable[str]) -> list[dict[str, Any]]:
    wanted = list(values)
    rows: list[dict[str, Any]] = []
    for start in range(0, len(wanted), _CHUNK):
        query = table.select().where(table.c[column].in_(wanted[start : start + _CHUNK]))
        rows += [
            {key: value for key, value in row.items() if value is not None and not _SECRET_KEY.search(key)}
            for row in session.execute(query).mappings()
        ]
    return rows


def _referencing_columns(target: Table) -> list[tuple[Table, str]]:
    return [(table, key.parent.name) for table in Base.metadata.sorted_tables for key in table.foreign_keys if key.column.table is target]


def _ordered(found: dict[str, _Rows]) -> dict[str, list[dict[str, Any]]]:
    """Без пустых таблиц и в устойчивом порядке: отпечаток не должен зависеть от порядка выдачи строк базой."""
    return {table: [rows[key] for key in sorted(rows)] for table, rows in sorted(found.items()) if rows}


def collect_snapshot(record: Any, session: Session) -> dict[str, Any]:
    """Строки, которые исчезнут вместе с record («removed»), и самостоятельные записи, ссылающиеся на неё («linked»)."""
    root: Table = record.__table__
    removed: dict[str, _Rows] = {}
    linked: dict[str, _Rows] = {}
    queue: list[tuple[Table, list[str]]] = [(root, [record.id])]
    while queue:
        parent, ids = queue.pop()
        for table, column in _referencing_columns(parent):
            independent = (table.name, column) in _INDEPENDENT_LINKS
            if independent and parent is not root:
                continue
            bucket = (linked if independent else removed).setdefault(table.name, {})
            new = {row["id"]: row for row in _select_rows(session, table, column, ids) if row["id"] not in bucket}
            bucket.update(new)
            if new and not independent:
                queue.append((table, list(new)))
    owners = [record.id, *chain.from_iterable(removed.values())]
    for table in POLYMORPHIC_TABLES:
        removed.setdefault(table.name, {}).update((row["id"], row) for row in _select_rows(session, table, "owner_id", owners))
    return {"record": _select_rows(session, root, "id", [record.id])[0], "removed": _ordered(removed), "linked": _ordered(linked)}


def fingerprint(snapshot: dict[str, Any]) -> str:
    text = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ensure_unchanged(snapshot: dict[str, Any], plan_token: str | None) -> None:
    """409, если отпечаток из предпросмотра не совпал с текущим. Без отпечатка (скрипт, старый клиент) проверки нет."""
    if plan_token is not None and plan_token != fingerprint(snapshot):
        raise HTTPException(409, detail={"code": ErrorCode.STALE_RECORD, "message": _STALE_MESSAGE})


def _reference_names(snapshot: dict[str, Any], root: str, session: Session) -> dict[str, str]:
    """id → название для всего, на что ссылаются строки снимка: по одним UUID через год ничего не восстановить."""
    wanted: dict[Table, set[str]] = {}
    groups = chain([(root, [snapshot["record"]])], snapshot["removed"].items(), snapshot["linked"].items())
    for name, rows in groups:
        for key in Base.metadata.tables[name].foreign_keys:
            wanted.setdefault(key.column.table, set()).update(row[key.parent.name] for row in rows if key.parent.name in row)
    for row in snapshot["removed"].get("information_system_sources", []):
        if row.get("source_type") in OWNER_TABLES and "owner_id" in row:
            wanted.setdefault(OWNER_TABLES[row["source_type"]], set()).add(row["owner_id"])
    names: dict[str, str] = {}
    for table, ids in wanted.items():
        for row in _select_rows(session, table, "id", sorted(ids)):
            label = ", ".join(str(row[column]) for column in _NAME_COLUMNS if column in row)
            if label:
                names[row["id"]] = label
    return names


def load_snapshot(stored: str) -> dict[str, Any]:
    """Снимок из колонки audit_log.snapshot."""
    if stored.startswith(_PACKED):
        stored = zlib.decompress(base64.b64decode(stored[len(_PACKED) :])).decode("utf-8")
    return json.loads(stored)


def pack_snapshot(record: Any, snapshot: dict[str, Any], session: Session) -> str:
    """Значение колонки audit_log.snapshot: таблица, record, removed, linked и names — сжатые (строки повторяются, выигрыш в разы)."""
    table = record.__tablename__
    data = {"table": table, **snapshot, "names": _reference_names(snapshot, table, session)}
    text = json.dumps(data, ensure_ascii=False, default=str)
    return _PACKED + base64.b64encode(zlib.compress(text.encode("utf-8"))).decode("ascii")
