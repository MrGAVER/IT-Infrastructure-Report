"""Успешный вход фиксируется одним коммитом: сброс счётчика, сессия и запись `LOGIN` в журнале — вместе или никак.

Раньше `authenticate` коммитил сброс счётчика, затем `create_session` коммитил дважды (уборка просроченных сессий и новая строка), затем
коммитилась запись аудита. Сбой между шагами оставлял сессию без записи `LOGIN`, а «знакомый адрес» строится именно на записях `LOGIN`:
потеря записи тихо лишала адрес этого статуса. Запуск: pytest backend/tests/test_login_single_commit.py -v
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, func, select

from app.constants import AuditAction
from app.models import AuditLog, AuthSession
from app.services import auth as auth_module
from app.services.auth import login as login_module
from app.services.auth.sessions import cleanup_expired_sessions, create_session

PASSWORD = "Strong-passw0rd!"


@pytest.fixture()
def user(db_session):
    created = auth_module.create_user(db_session, username="alice", password=PASSWORD, role="viewer")
    created.failed_attempts = 3
    db_session.commit()
    return created


def _count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_a_successful_login_is_one_commit(db_session, user):
    commits: list[int] = []
    event.listen(db_session, "after_commit", lambda _session: commits.append(1))
    _, token = auth_module.authenticate(db_session, "alice", PASSWORD)
    assert token
    assert len(commits) == 1, f"вход зафиксирован {len(commits)} коммитами"
    assert _count(db_session, AuthSession) == 1
    assert db_session.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == AuditAction.LOGIN)) == 1
    db_session.refresh(user)
    assert user.failed_attempts == 0 and user.last_login_at is not None


def test_a_failure_while_writing_the_audit_record_leaves_no_session_and_no_reset_counter(db_session, user, monkeypatch):
    def broken_audit(*_args, **_kwargs):
        raise RuntimeError("журнал недоступен")

    monkeypatch.setattr(login_module, "audit", broken_audit)
    with pytest.raises(RuntimeError):
        auth_module.authenticate(db_session, "alice", PASSWORD)
    db_session.rollback()  # так поступит обработчик запроса: незафиксированное пропадает

    assert _count(db_session, AuthSession) == 0, "сессия без записи LOGIN в журнале"
    db_session.refresh(user)
    assert user.failed_attempts == 3 and user.last_login_at is None


def test_the_throttle_is_reset_only_after_the_commit(db_session, user, monkeypatch):
    resets: list[tuple] = []
    monkeypatch.setattr(login_module.login_throttle, "reset", lambda key: resets.append(key))
    monkeypatch.setattr(login_module, "audit", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("сбой")))
    with pytest.raises(RuntimeError):
        auth_module.authenticate(db_session, "alice", PASSWORD)
    assert resets == [], "троттлинг сброшен до того, как вход зафиксирован"


class TestSessionHelpersCommitOnRequest:
    def test_create_session_does_not_commit_when_asked_not_to(self, db_session, user):
        create_session(db_session, user, commit=False)
        db_session.rollback()
        assert _count(db_session, AuthSession) == 0

    def test_create_session_commits_by_default(self, db_session, user):
        create_session(db_session, user)
        db_session.rollback()
        assert _count(db_session, AuthSession) == 1

    def test_cleanup_does_not_commit_when_asked_not_to(self, db_session, user, monkeypatch):
        from datetime import timedelta

        from app.services.auth._common import naive_utc_now

        db_session.add(AuthSession(token_hash="x" * 64, user_id=user.id, expires_at=naive_utc_now() - timedelta(hours=1)))
        db_session.commit()
        assert cleanup_expired_sessions(db_session, commit=False) == 1
        db_session.rollback()
        assert _count(db_session, AuthSession) == 1
