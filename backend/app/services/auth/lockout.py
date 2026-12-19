"""Блокировка учётной записи после серии неверных паролей — общая для входа и смены пароля.

Счётчик неудач считается атомарным UPDATE в самой БД, при пороге AUTH_MAX_FAILED_ATTEMPTS запись блокируется на
AUTH_LOCKOUT_MINUTES, каждая неудача попадает в журнал аудита. Троттлинг по адресу и логину (в памяти процесса) — отдельная
защита, она живёт рядом со входом (auth/login.py)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import case, select, update
from sqlalchemy.orm import Session

from ... import config
from ...constants import AuditAction, ErrorCode
from ...models import AuditLog, User
from ..actor_context import Actor
from ..crud import audit


def is_known_client(session: Session, user_id: str, client_ip: Optional[str], now: datetime) -> bool:
    """Входил ли этот пользователь успешно с этого адреса за последние AUTH_KNOWN_CLIENT_DAYS дней.

    Источник — записи LOGIN журнала аудита (в них хранится адрес входа), а не таблица сессий: просроченные сессии удаляются при
    каждом входе любого пользователя (cleanup_expired_sessions), так что «память» об адресе жила бы часы, а не дни. Журнал только
    растёт. Неизвестный адрес (нет данных о клиенте) знакомым не считается; неудачные входы и чужие входы с того же адреса — тоже."""
    if not client_ip:
        return False
    since = now - timedelta(days=config.settings.auth_known_client_days)
    found = session.scalar(
        select(AuditLog.id)
        .where(
            AuditLog.action == AuditAction.LOGIN,
            AuditLog.entity_type == "auth",
            AuditLog.actor_id == user_id,
            AuditLog.actor_ip == client_ip,
            AuditLog.created_at >= since,
        )
        .limit(1)
    )
    return found is not None


def account_locked(locked_until: datetime, now: datetime) -> HTTPException:
    remaining_minutes = max(1, int((locked_until - now).total_seconds() // 60) + 1)
    return HTTPException(
        423,
        {
            "message": (
                "Учётная запись временно заблокирована после серии неудачных попыток входа. Повторите попытку через "
                f"{remaining_minutes} мин."
            ),
            "code": ErrorCode.ACCOUNT_LOCKED,
        },
    )


def register_failed_password(
    session: Session,
    user: User,
    *,
    details: str,
    now: datetime,
    actor: Optional[Actor] = None,
) -> bool:
    """Учёт неверного пароля — общий для входа и смены пароля: счётчик `failed_attempts`, блокировка учётной записи на
    AUTH_LOCKOUT_MINUTES при достижении AUTH_MAX_FAILED_ATTEMPTS и запись LOGIN_FAILED в журнал аудита. Возвращает True, если эта
    попытка заблокировала учётную запись. actor не передан — автор берётся из контекста запроса (см. crud.audit).

    Инвариант: счётчик, блокировка и запись аудита фиксируются одним commit — вместе или никак. Счётчик и блокировка меняются одним
    атомарным UPDATE в самой БД (а не read-modify-write в Python): два параллельных неверных пароля одного пользователя, даже из разных
    процессов за общей БД, не потеряют попытку из порога. Достигнут порог — failed_attempts сбрасывается в 0, а не растёт дальше,
    поэтому «0 после UPDATE» и значит «эта попытка заблокировала запись». Значение читается отдельным SELECT в той же транзакции:
    строка заблокирована собственным UPDATE до commit, и чужая попытка между ними не вклинится (RETURNING не нужен — так совместимо
    со старыми сборками SQLite)."""
    limit = config.settings.auth_max_failed_attempts
    locked_until = now + timedelta(minutes=config.settings.auth_lockout_minutes)
    reached = User.failed_attempts + 1 >= limit
    session.execute(
        update(User)
        .where(User.id == user.id)
        .values(
            failed_attempts=case((reached, 0), else_=User.failed_attempts + 1),
            locked_until=case((reached, locked_until), else_=User.locked_until),
        )
    )
    locked_now = session.scalar(select(User.failed_attempts).where(User.id == user.id)) == 0
    audit(
        session, "auth", user.id, AuditAction.LOGIN_FAILED, details + (" — учётная запись заблокирована" if locked_now else ""), actor=actor
    )
    session.commit()
    return locked_now
