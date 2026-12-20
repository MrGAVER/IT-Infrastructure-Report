"""Код-ревью 2.166.1, п. 5: неверный пароль — счётчик, блокировка и запись аудита фиксируются одной транзакцией.

Раньше register_failed_password делал три commit подряд: сбой между ними оставлял счётчик увеличенным без записи LOGIN_FAILED
(или блокировку без аудита). Журнал аудита — значимый артефакт безопасности, поэтому «вместе или никак».
Запуск: pytest backend/tests/test_review_2166_lockout_transaction.py -v
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.constants import AuditAction
from app.models import AuditLog, User
from app.services.actor_context import Actor
from app.services.auth import lockout
from app.services.auth.lockout import register_failed_password
from app.services.auth._common import naive_utc_now


@pytest.fixture
def user(db_session):
    account = User(username="lockout-user", password_hash="x", role="viewer")
    db_session.add(account)
    db_session.commit()
    return account


def _actor(account: User) -> Actor:
    return Actor(account.id, account.username, "10.0.0.7")


def _state(db_session, user_id: str):
    db_session.expire_all()
    return db_session.execute(select(User.failed_attempts, User.locked_until).where(User.id == user_id)).one()


def _failed_logins(db_session) -> list[AuditLog]:
    return list(db_session.scalars(select(AuditLog).where(AuditLog.action == AuditAction.LOGIN_FAILED)))


def test_a_failed_password_is_recorded_with_a_single_commit(db_session, user, monkeypatch):
    commits: list[int] = []
    original = db_session.commit
    monkeypatch.setattr(db_session, "commit", lambda: (commits.append(1), original())[1])

    locked = register_failed_password(db_session, user, details="Неудачная попытка", now=naive_utc_now(), actor=_actor(user))

    assert locked is False
    assert len(commits) == 1
    assert _state(db_session, user.id).failed_attempts == 1
    assert len(_failed_logins(db_session)) == 1


def test_an_audit_failure_leaves_the_counter_untouched(db_session, user, monkeypatch):
    def broken_audit(*_args, **_kwargs):
        raise RuntimeError("журнал недоступен")

    monkeypatch.setattr(lockout, "audit", broken_audit)

    with pytest.raises(RuntimeError):
        register_failed_password(db_session, user, details="Неудачная попытка", now=naive_utc_now(), actor=_actor(user))
    db_session.rollback()

    state = _state(db_session, user.id)
    assert state.failed_attempts == 0  # счётчик не вырос без записи в журнал
    assert state.locked_until is None


def test_reaching_the_limit_locks_the_account_and_resets_the_counter(db_session, user, override_settings):
    override_settings(auth_max_failed_attempts=2, auth_lockout_minutes=15.0)
    now = naive_utc_now()

    assert register_failed_password(db_session, user, details="Попытка 1", now=now, actor=_actor(user)) is False
    assert _state(db_session, user.id).failed_attempts == 1

    assert register_failed_password(db_session, user, details="Попытка 2", now=now, actor=_actor(user)) is True
    state = _state(db_session, user.id)
    assert state.failed_attempts == 0
    assert state.locked_until == now + timedelta(minutes=15)
    details = sorted(row.details for row in _failed_logins(db_session))
    assert details == ["Попытка 1", "Попытка 2 — учётная запись заблокирована"]


def test_a_limit_of_one_locks_on_the_first_failure(db_session, user, override_settings):
    override_settings(auth_max_failed_attempts=1)

    assert register_failed_password(db_session, user, details="Попытка", now=naive_utc_now(), actor=_actor(user)) is True
    assert _state(db_session, user.id).locked_until is not None
