"""Восстановление удалённого по снимку из журнала аудита (снимок пишет cascade_delete.remove).

Только по записи журнала, не по присланному файлу: так в базу не попадут строки, которых сервер сам не сохранял.
Всё или ничего, одной транзакцией под блокировкой записи. 409 — запись уже есть, пропало то, на что она ссылалась,
или за это время заняты её имя, номер либо порт соседа.
Пример: restore(entry_id, session)  # → {"status": "restored", "id": ..., "resource": "vms", "rows": 4, "skipped_links": 0}
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import Date, DateTime, Table, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..constants import AuditAction, ErrorCode
from ..models import AuditLog, Base
from .crud.audit_log import audit
from .db_locks import lock_for_write
from .deletion_snapshot import OWNER_TABLES, OWNING_TABLE_NAMES, POLYMORPHIC_TABLES, load_snapshot
from .sql_batching import chunked
from .text_safety import clean_text
from .validation import duplicate_system_name, validate_connection

_LISTED_MISSING = 5


def _conflict(message: str) -> HTTPException:
    return HTTPException(409, detail={"code": ErrorCode.INTEGRITY_ERROR, "message": message})


def _existing(session: Session, table: Table, ids: set[str]) -> set[str]:
    wanted = sorted(ids)
    found: set[str] = set()
    for chunk in chunked(wanted):
        found.update(session.scalars(select(table.c.id).where(table.c.id.in_(chunk))))
    return found


def _check_references(rows: dict[str, list[dict[str, Any]]], names: dict[str, str], session: Session) -> None:
    """Всё, на что ссылаются восстанавливаемые строки, должно быть либо среди них, либо в базе."""
    wanted: dict[Table, set[str]] = {}
    for name, table_rows in rows.items():
        for key in Base.metadata.tables[name].foreign_keys:
            wanted.setdefault(key.column.table, set()).update(row[key.parent.name] for row in table_rows if key.parent.name in row)
    for row in rows.get("information_system_sources", []):
        if row.get("source_type") in OWNER_TABLES and "owner_id" in row:  # владелец размещения — без внешнего ключа
            wanted.setdefault(OWNER_TABLES[row["source_type"]], set()).add(row["owner_id"])
    missing: list[str] = []
    for table, ids in wanted.items():
        absent = ids - {row["id"] for row in rows.get(table.name, [])}
        absent -= _existing(session, table, absent)
        missing += [names.get(item, item) for item in absent]
    if missing:
        listed = ", ".join(f"«{name}»" for name in sorted(missing)[:_LISTED_MISSING])
        more = f" и ещё {len(missing) - _LISTED_MISSING}" if len(missing) > _LISTED_MISSING else ""
        raise _conflict(f"Восстановить нельзя: с тех пор удалено то, на что ссылались данные — {listed}{more}. Сначала верните это.")


def _check_owners(rows: dict[str, list[dict[str, Any]]], session: Session) -> None:
    """IP-адреса, открытые порты и ПО привязаны к владельцу без внешнего ключа: без владельца они повисли бы в базе."""
    orphans = {row["owner_id"] for table in POLYMORPHIC_TABLES for row in rows.get(table.name, []) if "owner_id" in row}
    for name in OWNING_TABLE_NAMES:
        orphans -= {row["id"] for row in rows.get(name, [])}
        orphans -= _existing(session, Base.metadata.tables[name], orphans)
    if orphans:
        raise _conflict("Восстановить нельзя: удалено то, чему принадлежали эти данные (устройство, порт или ВМ). Сначала верните его.")


def _busy_addresses(rows: dict[str, list[dict[str, Any]]], session: Session) -> list[str]:
    """Восстановленные IP-адреса, которые теперь есть больше одного раза. Дубли приложение допускает, поэтому это предупреждение."""
    addresses = sorted({row["ip_address"] for row in rows.get("ip_addresses", [])})
    if not addresses:
        return []
    table = Base.metadata.tables["ip_addresses"]
    busy: list[str] = []
    for chunk in chunked(addresses):  # один адрес попадает в одну порцию: счёт по нему не делится
        query = select(table.c.ip_address).where(table.c.ip_address.in_(chunk))
        busy += session.scalars(query.group_by(table.c.ip_address).having(func.count() > 1))
    return sorted(busy)


def _duplicate_name(table: Table, record: dict[str, Any], session: Session) -> str | None:
    """Системное имя восстановленного устройства, если за это время его получило другое. Дубли допустимы — это предупреждение."""
    if table.name != "physical_devices":
        return None
    name = clean_text(record.get("system_name") or "")
    return name if duplicate_system_name(session, name, record["id"]) else None


def _values(table: Table, row: dict[str, Any]) -> dict[str, Any]:
    """Значения для INSERT. В снимке нет пустых полей: им явно ставится NULL, чтобы не подставились значения по умолчанию."""
    values: dict[str, Any] = {}
    for column in table.columns:
        value = row.get(column.name)
        if value is not None and isinstance(column.type, DateTime):
            value = datetime.fromisoformat(value)
        elif value is not None and isinstance(column.type, Date):
            value = date.fromisoformat(value)
        elif isinstance(value, str):  # снимок в журнале мог быть сделан до чистки входных данных
            value = clean_text(value)
        if column.name in row or column.nullable:
            values[column.name] = value
    return values


def _relink(linked: dict[str, list[dict[str, Any]]], root: Table, record_id: str, session: Session) -> int:
    """Возвращает ссылки самостоятельным записям, отвязанным при удалении. Уже занятые новым значением не трогает; их число."""
    skipped = 0
    for name, table_rows in linked.items():
        table = Base.metadata.tables[name]
        columns = [key.parent.name for key in table.foreign_keys if key.column.table is root]
        for row in table_rows:
            for column in columns:
                if row.get(column) != record_id:
                    continue
                update = table.update().where(table.c.id == row["id"], table.c[column].is_(None)).values({column: record_id})
                skipped += 0 if session.execute(update).rowcount else 1
    return skipped


def _restore_note(created_at: datetime, total: int, skipped: int, busy: list[str], duplicate: str | None) -> str:
    """Текст записи журнала о восстановлении вместе с предупреждениями."""
    note = f"Восстановлено из снимка удаления от {created_at:%d.%m.%Y %H:%M} UTC: строк {total}"
    if skipped:
        note += f"; не возвращено ссылок (уже заняты другими): {skipped}"
    if busy:
        note += f"; адреса заняты и другими записями: {', '.join(busy)}"
    if duplicate:
        note += f"; имя «{duplicate}» уже занято другим устройством"
    return note


def restore(entry_id: str, session: Session) -> dict[str, Any]:
    lock_for_write(session)
    entry = session.get(AuditLog, entry_id)
    if entry is None or entry.snapshot is None:
        raise HTTPException(404, "Снимок не найден")
    data = load_snapshot(entry.snapshot)
    rows: dict[str, list[dict[str, Any]]] = {name: list(items) for name, items in data["removed"].items()}
    rows.setdefault(data["table"], []).append(data["record"])
    unknown = sorted({*rows, *data["linked"]} - set(Base.metadata.tables))
    if unknown:
        raise _conflict(f"Снимок сделан другой версией приложения: нет таблиц {', '.join(unknown)}")
    root = Base.metadata.tables[data["table"]]
    record_id = data["record"]["id"]
    if _existing(session, root, {record_id}):
        raise _conflict("Эта запись уже есть в реестре — вероятно, её уже восстановили.")
    _check_references(rows, data["names"], session)
    _check_owners(rows, session)
    # Порядок по внешним ключам; строки с владельцем без внешнего ключа — после самих владельцев.
    order = sorted(Base.metadata.sorted_tables, key=lambda table: table in POLYMORPHIC_TABLES)
    try:
        for table in order:
            for row in rows.get(table.name, []):
                session.execute(table.insert().values(_values(table, row)))
        skipped = _relink(data["linked"], root, record_id, session)
        for row in rows.get("connections", []):
            if row.get("is_active", True):  # порт соседа за это время могли занять другим подключением
                validate_connection(row, session, row["id"])
        busy = _busy_addresses(rows, session)
        duplicate = _duplicate_name(root, data["record"], session)
        total = sum(len(items) for items in rows.values())
        note = _restore_note(entry.created_at, total, skipped, busy, duplicate)
        audit(session, entry.entity_type, record_id, AuditAction.CREATE, note)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise _conflict("Восстановить нельзя: за это время заняты имя, номер или место, которые были у удалённой записи.") from exc
    except Exception:
        session.rollback()
        raise
    return {
        "status": "restored",
        "id": record_id,
        "resource": entry.entity_type,
        "rows": total,
        "skipped_links": skipped,
        "busy_addresses": busy,
        "duplicate_name": duplicate,
    }
