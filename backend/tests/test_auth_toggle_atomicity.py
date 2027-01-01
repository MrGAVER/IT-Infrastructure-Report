"""Переключатель аутентификации и запись о нём в журнале — одна транзакция: без записи защита не переключается.

Запуск: pytest backend/tests/test_auth_toggle_atomicity.py -v
"""

from __future__ import annotations

import pytest
from app.models import AuditLog, AuthSettings
from app.services import auth as auth_module
from app.services.auth import settings as settings_module
from sqlalchemy import func, select


def _audit_records(session) -> int:
    return session.scalar(select(func.count(AuditLog.id)).where(AuditLog.entity_type == "auth")) or 0


@pytest.fixture()
def with_admin(db_session):
    auth_module.create_user(db_session, username="admin", password="Adm1n-passw0rd", role="admin")
    return db_session


@pytest.mark.parametrize("initial", [False, True], ids=["включение", "выключение"])
def test_failed_audit_keeps_the_previous_state(with_admin, monkeypatch, initial):
    session = with_admin
    if initial:
        settings_module.set_auth_enabled(session, True)
    records_before = _audit_records(session)

    def broken_audit(*args, **kwargs):
        raise RuntimeError("журнал недоступен")

    monkeypatch.setattr(settings_module, "audit", broken_audit)
    with pytest.raises(RuntimeError):
        settings_module.set_auth_enabled(session, not initial)
    session.rollback()  # то же делает get_db, закрывая сессию запроса

    assert session.get(AuthSettings, "singleton", populate_existing=True).enabled is initial
    assert _audit_records(session) == records_before


def test_successful_toggle_writes_state_and_record_together(with_admin):
    session = with_admin

    settings_module.set_auth_enabled(session, True)

    assert session.get(AuthSettings, "singleton", populate_existing=True).enabled is True
    assert _audit_records(session) == 1
