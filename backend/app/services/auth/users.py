"""Учётные записи: поиск, создание, изменение, удаление, смена собственного пароля, защита последнего администратора."""

from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...constants import AuditAction, ErrorCode, UserRole
from ...models import User, normalize_username
from ..crud import audit
from ..db_locks import lock_for_write
from ..preferences import delete_user_preferences
from ..timeutil import iso_utc
from ._common import naive_utc_now, request_client_ip
from .lockout import account_locked, register_failed_password
from .passwords import hash_password, password_hash_slot, validate_password_strength, verify_password
from .proxy_headers import client_ip_is_reliable
from .sessions import revoke_all_sessions, revoke_all_sessions_except


def find_user_by_username(session: Session, username: str) -> Optional[User]:
    """Регистронезависимый поиск по уникальному индексу username_key (normalize_username: пробелы по краям и casefold на стороне
    Python, а не SQL lower() — SQLite lower() не умеет в кириллицу)."""
    key = normalize_username(username)
    if not key:
        return None
    return session.scalars(select(User).where(User.username_key == key)).first()


def _duplicate_username_error(username: str) -> HTTPException:
    return HTTPException(409, {"message": f"Пользователь «{username}» уже существует.", "code": ErrorCode.DUPLICATE_USERNAME})


def _is_username_conflict(error: IntegrityError) -> bool:
    """Нарушение уникальности именно имени (а не чего-то другого): в тексте ошибки SQLite и PostgreSQL названа колонка или ограничение."""
    return "username" in str(error.orig).lower()


def _commit_catching_username_conflict(session: Session, requested_username: Optional[str]) -> None:
    """commit(); гонку за имя (другой запрос успел занять его между проверкой в коде и сохранением) превращает в 409 и откатывает сессию."""
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        if requested_username is not None and _is_username_conflict(error):
            raise _duplicate_username_error(requested_username.strip()) from error
        raise


def lock_active_admins(session: Session) -> list[User]:
    """Блокирует и возвращает ВСЕХ активных администраторов (не исключая никого) — для связки «посчитал, затем изменил».

    Без блокировки два администратора, одновременно понижающие друг друга, оба видят «остаётся ещё один» — и администраторов не
    остаётся вовсе. SQLite: блокировка записи всей базы (lock_for_write) — второй запрос читает список уже после commit первого.
    PostgreSQL: FOR UPDATE по одному и тому же набору строк в обеих транзакциях. Блокировать «всех, кроме изменяемого» нельзя:
    наборы двух запросов не пересеклись бы. ORDER BY задаёт единый порядок захвата строк — без взаимной блокировки."""
    lock_for_write(session)
    stmt = select(User).where(User.role == UserRole.ADMIN, User.is_active.is_(True)).order_by(User.id).with_for_update()
    return list(session.scalars(stmt).all())


def _lock_user_for_change(session: Session, user: User) -> User:
    """Блокирует администраторов и саму учётную запись и перечитывает её: обработчик загрузил объект ДО блокировки, а от его роли и
    активности зависит, нужна ли проверка последнего администратора. Порядок «сначала администраторы, потом запись» един для всех."""
    lock_active_admins(session)
    fresh = session.get(User, user.id, with_for_update=True, populate_existing=True)
    if fresh is None:
        raise HTTPException(404, "Пользователь не найден")
    return fresh


def ensure_not_last_admin(session: Session, user: User) -> None:
    """Запрещает удалить/деактивировать/понизить в правах единственную оставшуюся активную
    учётную запись администратора — иначе при включённой аутентификации администрировать её
    (в т.ч. снова выключить переключатель) стало бы физически некому, включая того, кто совершает
    это действие. Вызывающий должен находиться в той же транзакции, что и последующая мутация
    (см. lock_active_admins) — только тогда блокировка строк реально что-то гарантирует."""
    if user.role != UserRole.ADMIN or not user.is_active:
        return
    remaining_others = sum(1 for admin in lock_active_admins(session) if admin.id != user.id)
    if remaining_others == 0:
        raise HTTPException(
            400,
            {
                "message": "Нельзя удалить или лишить прав последнего активного администратора.",
                "code": ErrorCode.LAST_ADMIN_ACCOUNT,
            },
        )


def create_user(session: Session, *, username: str, password: str, role: str) -> User:
    username = username.strip()
    if not username:
        raise HTTPException(422, "Имя пользователя не может быть пустым")
    if role not in UserRole.ALL:
        raise HTTPException(422, f"Недопустимая роль: {role!r}")
    if find_user_by_username(session, username) is not None:
        raise _duplicate_username_error(username)
    validate_password_strength(password, username=username)
    with password_hash_slot():
        password_hash = hash_password(password)
    user = User(username=username, password_hash=password_hash, role=role, is_active=True)
    session.add(user)
    try:
        session.flush()  # id генерируется при flush и нужен записи аудита; нарушение уникальности имени проявится уже здесь
    except IntegrityError as error:
        session.rollback()  # гонка: другой запрос успел создать то же имя между проверкой выше и вставкой
        if _is_username_conflict(error):
            raise _duplicate_username_error(username) from error
        raise
    audit(session, "users", user.id, AuditAction.CREATE, f"Создана учётная запись «{username}» (роль: {role})")
    session.commit()  # учётная запись и запись аудита — одной транзакцией: не бывает пользователя без следа в журнале
    session.refresh(user)
    return user


def _prepare_identity(user: User, username: Optional[str], password: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Очищенное имя и хеш нового пароля (None — не меняются). Всё, что не требует блокировки: хеширование долгое, а на SQLite
    блокировка записи держит всю базу."""
    new_username = None
    if username is not None:
        new_username = username.strip()
        if not new_username:
            raise HTTPException(422, "Имя пользователя не может быть пустым")
    if password is None:
        return new_username, None
    validate_password_strength(password, username=new_username or user.username)
    with password_hash_slot():
        return new_username, hash_password(password)


def update_user(
    session: Session,
    user: User,
    *,
    username: Optional[str] = None,
    password: Optional[str] = None,
    role: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> User:
    if role is not None and role not in UserRole.ALL:
        raise HTTPException(422, f"Недопустимая роль: {role!r}")
    new_username, password_hash = _prepare_identity(user, username, password)
    user = _lock_user_for_change(session, user)
    demoting = (role is not None and role != UserRole.ADMIN and user.role == UserRole.ADMIN) or (is_active is False)
    if demoting:
        ensure_not_last_admin(session, user)

    changes: list[str] = []
    if new_username is not None:
        existing = find_user_by_username(session, new_username)
        if existing is not None and existing.id != user.id:
            raise _duplicate_username_error(new_username)
        if new_username != user.username:
            changes.append(f"имя: «{user.username}» → «{new_username}»")
            user.username = new_username
    if role is not None and role != user.role:
        changes.append(f"роль: «{user.role}» → «{role}»")
        user.role = role
    if is_active is not None and is_active != user.is_active:
        changes.append("активирована" if is_active else "деактивирована")
        user.is_active = is_active
    security_sensitive = is_active is False
    if password_hash is not None:
        user.password_hash = password_hash
        user.failed_attempts = 0
        user.locked_until = None
        changes.append("сменён пароль")
        security_sensitive = True

    # Изменение, запись аудита и отзыв сессий — ОДНА транзакция. Раньше это были три commit(): процесс, упавший между
    # первым и последним, оставлял новый пароль (или деактивацию) при ещё действующих старых токенах и без записи в журнале.
    if changes:
        audit(session, "users", user.id, AuditAction.UPDATE, "; ".join(changes))
    if security_sensitive:
        # Смена пароля или деактивация должны немедленно аннулировать уже выданные токены —
        # иначе украденный/оставленный открытым токен продолжал бы работать до истечения TTL.
        revoke_all_sessions(session, user.id, commit=False)
    _commit_catching_username_conflict(session, username)
    session.refresh(user)
    return user


def delete_user(session: Session, user: User) -> None:
    user = _lock_user_for_change(session, user)
    ensure_not_last_admin(session, user)
    username = user.username
    delete_user_preferences(session, user.id)  # у AppPreference.owner внешнего ключа нет — каскада не будет
    session.delete(user)  # ON DELETE CASCADE (AuthSession.user_id) снимает и его сессии
    audit(session, "users", user.id, AuditAction.DELETE, f"Удалена учётная запись «{username}»")
    session.commit()


def change_own_password(
    session: Session,
    user: User,
    *,
    current_password: str,
    new_password: str,
    keep_token: Optional[str] = None,
    request: Optional[Request] = None,
) -> User:
    """Самостоятельная смена ПОЛЬЗОВАТЕЛЕМ СВОЕГО пароля — доступна любой роли, включая viewer
    (см. ROLE_CHECK_EXEMPT_PATHS), в отличие от update_user (смена ЧУЖОГО пароля — только admin).
    Требует текущий пароль: иначе кратковременно угнанная сессия (расшаренный компьютер,
    забытая открытой вкладка) позволяла бы захватить учётку насовсем, просто задав новый пароль.
    keep_token — токен запроса, которым вызвана сама эта смена: его сессия не отзывается, иначе
    пользователь тут же вылетел бы из только что открытой вкладки настроек; отзываются все
    ОСТАЛЬНЫЕ его сессии — тот же принцип, что и при смене пароля администратором в update_user.
    request — запрос клиента: из него берутся адрес и его надёжность для квоты одновременных проверок
    (см. passwords.password_hash_slot)."""
    now = naive_utc_now()
    if user.locked_until and user.locked_until > now:
        # Как при входе: пока учётная запись заблокирована, пароль не проверяется. Без этого владелец (или тот, кто получил
        # его токен) продолжал бы подбирать пароль через этот эндпоинт и после блокировки.
        raise account_locked(user.locked_until, now)
    client_ip, ip_is_reliable = request_client_ip(request), client_ip_is_reliable(request)
    with password_hash_slot(client_ip, reliable=ip_is_reliable):
        current_password_ok = verify_password(current_password, user.password_hash)
    if not current_password_ok:
        # Ошибка в поле формы, а не «сессия недействительна»: 401 в этом API означает отсутствующий или недействительный токен
        # (клиент по нему завершает сессию), поэтому здесь 422 с собственным кодом. Попытка засчитывается так же, как неверный
        # пароль при входе: тот, у кого оказался чужой токен, не должен подбирать пароль без ограничений и без следа в журнале.
        register_failed_password(session, user, details=f"Неверный текущий пароль при смене пароля «{user.username}»", now=now)
        raise HTTPException(422, {"message": "Текущий пароль указан неверно.", "code": ErrorCode.WRONG_CURRENT_PASSWORD})
    validate_password_strength(new_password, username=user.username)
    with password_hash_slot(client_ip, reliable=ip_is_reliable):
        user.password_hash = hash_password(new_password)
    user.failed_attempts = 0
    user.locked_until = None
    # Новый хеш, запись аудита и отзыв остальных сессий — одна транзакция (см. update_user): иначе сбой между commit()
    # оставил бы старые токены действующими при уже сменённом пароле.
    audit(session, "users", user.id, AuditAction.UPDATE, f"«{user.username}» сменил(а) собственный пароль")
    revoke_all_sessions_except(session, user.id, keep_token, commit=False)
    session.commit()
    session.refresh(user)
    return user


def serialize_user(user: User) -> dict:
    """Публичное представление пользователя — намеренно без password_hash/failed_attempts."""
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "is_active": user.is_active,
        "last_login_at": iso_utc(user.last_login_at),
        "locked": bool(user.locked_until and user.locked_until > naive_utc_now()),
        "created_at": iso_utc(user.created_at),
    }
