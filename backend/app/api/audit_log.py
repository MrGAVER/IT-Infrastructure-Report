from __future__ import annotations

from typing import Any

import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import MAX_PAGE_OFFSET, MAX_SEARCH_LENGTH
from ..db import get_db
from ..models import AuditLog, AuditSettings
from ..services.deletion_restore import restore
from ..services.deletion_snapshot import load_snapshot
from ..schemas import AuditSettingsOut, AuditSettingsSaveOut, AuditSettingsUpdate
from ..services.auth import require_admin_if_auth_enabled
from ..services.audit_query import AuditQuery, list_audit_log
from ..services.audit_retention import (
    get_audit_settings,
    known_client_window_days,
    retention_shorter_than_known_client_window,
    retention_state,
    run_scheduled_cleanup_in_own_session,
    update_retention,
)
from ..services.timeutil import iso_utc

# Записи журнала приложение пишет само (crud.audit()), через API их не изменить. Доступ — только администратору (при включённой
# аутентификации) и ко всему роутеру сразу, включая настройки аудита: новый маршрут здесь не может остаться без проверки роли.
router = APIRouter(prefix="/api/v1", tags=["Audit"], dependencies=[Depends(require_admin_if_auth_enabled)])


@router.get("/audit-log")
def audit_log_page(
    background: BackgroundTasks,
    q: str | None = Query(None, max_length=MAX_SEARCH_LENGTH),
    action: str | None = Query(None, max_length=50),
    entity_type: str | None = Query(None, max_length=100),
    offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET),
    limit: int = Query(24, ge=1, le=200),
    include_summary: bool = Query(True),
    session: Session = Depends(get_db),
):
    """Страница журнала аудита (новые сверху): поиск по деталям и id записи, фильтры по действию и
    разделу считаются на сервере. `total` — под теми же условиями; `summary` (всего и по действиям)
    и `entity_types` (разделы, встречающиеся в журнале) — по всему журналу; при `include_summary=false` их нет в ответе.

    Заодно — ленивый запуск очистки по сроку хранения (services/audit_retention.py): срок задан и прошли сутки с прошлой очистки. GET
    данные не удаляет: очистка ставится задачей после ответа и идёт в своей сессии, читателя журнала не задерживает и его страницу не
    ломает. Поэтому первая страница после смены срока ещё показывает не очищенные записи — очистка видна со следующего открытия."""
    query = AuditQuery(q=q, action=action, entity_type=entity_type)
    page = list_audit_log(session, query, offset=offset, limit=limit, include_summary=include_summary)
    background.add_task(run_scheduled_cleanup_in_own_session)
    return page


def _settings_fields(row: AuditSettings | None) -> dict[str, Any]:
    """Поля ответа настроек (имена и ISO-строки — забота транспорта, поэтому здесь, а не в сервисе)."""
    state = retention_state(row)
    return {
        "retention_days": state.retention_days,
        "is_default": state.is_default,
        "default_retention_days": state.default_retention_days,
        "max_retention_days": state.max_retention_days,
        "last_cleanup_at": iso_utc(state.last_cleanup_at),
        "known_client_days": known_client_window_days(),
        "shortens_known_client_window": retention_shorter_than_known_client_window(state.retention_days),
    }


@router.get("/audit-log/{entry_id}/snapshot")
def audit_log_snapshot(entry_id: str, session: Session = Depends(get_db)):
    """Всё удалённое вместе с записью (JSON-файл). 404 — записи нет или у неё нет снимка."""
    snapshot = session.scalar(select(AuditLog.snapshot).where(AuditLog.id == entry_id))
    if snapshot is None:
        raise HTTPException(404, "Снимок не найден")
    return Response(
        json.dumps(load_snapshot(snapshot), ensure_ascii=False, indent=1),
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=snapshot.json"},
    )


@router.post("/audit-log/{entry_id}/restore")
def audit_log_restore(entry_id: str, session: Session = Depends(get_db)):
    """Возвращает в реестр удалённое по снимку записи журнала. 404 — снимка нет, 409 — восстановить нельзя (причина в тексте)."""
    return restore(entry_id, session)


@router.get("/audit-log/settings", response_model=AuditSettingsOut)
def read_audit_settings(session: Session = Depends(get_db)) -> AuditSettingsOut:
    """Настройки аудита: действующий срок хранения (0 — не удалять), задан ли он в форме или действует умолчание, когда была очистка."""
    return AuditSettingsOut(**_settings_fields(get_audit_settings(session)))


@router.put("/audit-log/settings", response_model=AuditSettingsSaveOut, response_model_exclude_unset=True)
def update_audit_settings(payload: AuditSettingsUpdate, session: Session = Depends(get_db)) -> AuditSettingsSaveOut:
    """Меняет срок хранения журнала (`retention_days`: 0 — не удалять, null — сбросить к умолчанию, поле не передано — не менять).
    Новый срок сразу применяется: записи старше удаляются; `removed_now` — сколько удалено. Изменение пишется в журнал аудита."""
    patch = payload.model_dump(exclude_unset=True)
    if "retention_days" not in patch:
        return AuditSettingsSaveOut(**_settings_fields(get_audit_settings(session)))  # removed_now не задан → в ответ не попадает
    update = update_retention(session, patch["retention_days"])
    return AuditSettingsSaveOut(**_settings_fields(update.row), removed_now=update.removed, cleanup_failed=update.cleanup_failed)
