"""Удаление записи вместе с вложенными данными — общий сценарий для всех видов записей.

preview() — только чтение: что удалится («delete»), что останется без связи («detach»), что мешает («blockers») и отпечаток «token».
remove() — одна транзакция под блокировкой записи: план → мешающие записи (409) → снимок и сверка отпечатка → удаление вложенного →
assert_deletable() → сама запись → аудит со снимком. При любой ошибке откат целиком.

Вид записи описывает CascadeKind: services/device_deletion.py, information_system_deletion.py, deletion_kinds.py.
Пример: preview(VM, vm_id, session); remove(VM, vm_id, session, plan_token)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..constants import AuditAction, ErrorCode
from .crud.audit_log import audit, describe_record
from .crud.deletion import assert_deletable
from .db_locks import lock_for_write
from .deletion_plan import PlanEntry, non_empty, summarize
from .deletion_snapshot import collect_snapshot, ensure_unchanged, fingerprint, pack_snapshot
from .integrity import format_referenced_message, integrity_error_response


@dataclass(frozen=True)
class Sections:
    delete: list[PlanEntry] = field(default_factory=list)
    detach: list[PlanEntry] = field(default_factory=list)
    blockers: list[PlanEntry] = field(default_factory=list)


def _nothing(_record: Any, _session: Session) -> None:
    return None


def _record_header(record: Any) -> dict[str, Any]:
    return {"record": {"id": record.id, "name": record.name}}


@dataclass(frozen=True)
class CascadeKind:
    resource: str  # ключ MODEL_MAP
    model: type
    not_found: str
    describe: Callable[[Any, Session], Sections]
    remove_owned: Callable[[Any, Session], None] = _nothing  # всё, кроме самой записи
    header: Callable[[Any], dict[str, Any]] = _record_header  # кто удаляется — в ответе предпросмотра
    with_it: str = "Вместе с записью"
    blocked_hint: str = "Перенесите или отвяжите их, затем повторите."


def get_record(kind: CascadeKind, item_id: str, session: Session) -> Any:
    record = session.get(kind.model, item_id)
    if record is None:
        raise HTTPException(404, kind.not_found)
    return record


def preview(kind: CascadeKind, item_id: str, session: Session) -> dict[str, Any]:
    record = get_record(kind, item_id, session)
    # Отпечаток снимается ДО чтения плана: изменение между ними даст 409 при удалении, а не молчаливое удаление непоказанного.
    token = fingerprint(collect_snapshot(record, session))
    sections = kind.describe(record, session)
    blockers = non_empty(sections.blockers)
    return {
        **kind.header(record),
        "delete": non_empty(sections.delete),
        "detach": non_empty(sections.detach),
        "blockers": blockers,
        "can_delete": not blockers,
        "token": token,
    }


def remove(kind: CascadeKind, item_id: str, session: Session, plan_token: str | None = None) -> dict[str, str]:
    """409: REFERENCED_BY_OTHER_RECORDS — есть мешающие записи, STALE_RECORD — plan_token устарел. Тогда ничего не изменено."""
    lock_for_write(session)
    record = get_record(kind, item_id, session)
    sections = kind.describe(record, session)
    blockers = non_empty(sections.blockers)
    if blockers:
        refs = [(entry["label"], entry["count"]) for entry in blockers]
        message = f"{format_referenced_message(refs)} {kind.blocked_hint}"
        raise HTTPException(409, detail={"code": ErrorCode.REFERENCED_BY_OTHER_RECORDS, "message": message})
    snapshot = collect_snapshot(record, session)
    ensure_unchanged(snapshot, plan_token)
    snapshot_text = pack_snapshot(record, snapshot, session)  # до удаления: потом названия связанных записей не прочитать
    removed = summarize(non_empty(sections.delete)) or "вложенных данных нет"
    details = f"Удаление записи: {describe_record(record)}. {kind.with_it}: {removed}"
    if detached := summarize(non_empty(sections.detach)):
        details += f". Отвязано — {detached}"
    try:
        kind.remove_owned(record, session)
        session.flush()
        assert_deletable(kind.resource, item_id, session)  # ссылка, о которой вид записи не знает, отклоняет удаление
        session.delete(record)
        session.flush()
        audit(session, kind.resource, item_id, AuditAction.DELETE, details, snapshot=snapshot_text)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise integrity_error_response(kind.resource, exc) from exc
    except Exception:
        session.rollback()
        raise
    return {"status": "deleted", "id": item_id}
