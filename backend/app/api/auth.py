"""Роутер аутентификации: /api/v1/auth/*.

Публичные без токена (см. services/auth/gate.PUBLIC_API_PATHS): status, login.
Всё остальное защищено ASGI-middleware (services/auth/gate.py:AuthGateMiddleware) при AuthSettings.enabled=True;
при enabled=False реестр открыт целиком, как и весь остальной /api/*, это и есть однопользовательский
режим. /users и /settings дополнительно проверяют доступ явно (require_admin): при включённой
аутентификации — роль admin (middleware пропускает viewer'а на безопасные GET-запросы, а список учётных
записей viewer'у видеть не должен), при выключенной — доступ к первичной настройке (localhost либо токен
установки, см. require_setup_access), чтобы посторонний не смог завести администратора и включить аутентификацию.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from .. import config
from ..db import get_db
from ..models import User
from ..schemas import AuthSettingsUpdate, ChangePasswordRequest, LoginRequest, UserCreateRequest, UserUpdateRequest
from ..services.auth.proxy_headers import reliable_client_ip
from ..services.auth import (
    authenticate,
    change_own_password,
    clear_session_cookie,
    create_user,
    delete_user,
    get_or_create_auth_settings,
    list_active_sessions,
    require_admin,
    revoke_session,
    revoke_session_by_id,
    serialize_session,
    serialize_user,
    session_token_from_request,
    set_auth_enabled,
    set_session_cookie,
    update_user,
)

router = APIRouter(prefix="/api/v1/auth", tags=["Auth"])


def _session_token(request: Request) -> str | None:
    """Токен сессии запроса: заголовок Authorization (скрипты) главнее cookie `itr_session` (браузер)."""
    return session_token_from_request(request)


def _current_user(request: Request) -> User | None:
    return getattr(request.state, "user", None)


@router.get("/status")
def auth_status(session: Session = Depends(get_db)) -> dict:
    """Публичный: нужен экрану логина ДО того, как у клиента появится токен, чтобы решить —
    показывать форму входа или пропускать пользователя сразу (однопользовательский режим)."""
    settings_row = get_or_create_auth_settings(session)
    return {"enabled": settings_row.enabled, "session_ttl_hours": config.settings.auth_session_ttl_hours}


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response, session: Session = Depends(get_db)) -> dict:
    """Вход. Браузер получает HttpOnly-cookie сессии (интерфейс токен не видит); токен остаётся и в теле ответа — для скриптов,
    которые передают его заголовком Authorization: Bearer."""
    user, token = authenticate(session, payload.username, payload.password, request=request)
    set_session_cookie(response, request, token)
    return {"token": token, "user": serialize_user(user)}


@router.post("/logout")
def logout(request: Request, response: Response, session: Session = Depends(get_db)) -> dict:
    """Идемпотентен: вызывающему важен результат «я разлогинен», а не то, был ли токен ещё
    валиден на момент запроса — поэтому нет 401 на отсутствующий/уже недействительный токен.
    Cookie сессии снимается всегда: даже если токен уже не действует, браузеру незачем её хранить."""
    token = _session_token(request)
    if token:
        revoke_session(session, token)
    clear_session_cookie(response, request)
    return {"status": "ok"}


@router.get("/me")
def me(request: Request) -> dict:
    user = _current_user(request)
    enabled = bool(getattr(request.state, "auth_enabled", False))
    return {"enabled": enabled, "user": serialize_user(user) if user else None}


@router.get("/sessions")
def my_sessions(request: Request, session: Session = Depends(get_db)) -> list[dict]:
    """Список активных входов ТЕКУЩЕГО пользователя (не всех пользователей) — «где я ещё
    залогинен», без прав администратора это же не требует. Поле current — сессия, которой
    выполнен именно этот запрос (см. serialize_session), чтобы UI мог её пометить/не давать
    случайно отозвать вместо обычного logout."""
    user = _current_user(request)
    if user is None:
        raise HTTPException(400, "Аутентификация выключена — сессии не отслеживаются.")
    current_token = _session_token(request)
    return [serialize_session(row, current_token=current_token) for row in list_active_sessions(session, user.id)]


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_my_session(session_id: str, request: Request, session: Session = Depends(get_db)) -> None:
    """Отзыв ОДНОЙ из своих сессий (например, «выйти на телефоне» из списка на компьютере).
    Не требует роли admin (см. ROLE_CHECK_EXEMPT_PREFIXES в services/auth/gate.py) — но revoke_session_by_id
    сам ограничивает действие сессиями ТЕКУЩЕГО пользователя, так что отозвать чужую нельзя."""
    user = _current_user(request)
    if user is None:
        raise HTTPException(400, "Аутентификация выключена — сессии не отслеживаются.")
    if not revoke_session_by_id(session, user.id, session_id):
        raise HTTPException(404, "Сессия не найдена")


@router.put("/me/password")
def change_my_password(payload: ChangePasswordRequest, request: Request, session: Session = Depends(get_db)) -> dict:
    """Самостоятельная смена СВОЕГО пароля — доступна любой роли, включая viewer (см.
    ROLE_CHECK_EXEMPT_PATHS), в отличие от PUT /users/{id} (смена ЧУЖОГО пароля — только admin)."""
    actor = _current_user(request)
    if actor is None:
        raise HTTPException(400, "Аутентификация выключена.")
    # request.state.user загружен И принадлежит сессии БД, открытой и уже закрытой в middleware
    # (см. AuthGateMiddleware) — мутировать/session.refresh() его в ЭТОЙ (Depends(get_db))
    # сессии нельзя, SQLAlchemy кинет "not persistent within this Session". Дозагружаем по id.
    user = _get_user_or_404(session, actor.id)
    updated = change_own_password(
        session,
        user,
        current_password=payload.current_password,
        new_password=payload.new_password,
        client_ip=reliable_client_ip(request),
        keep_token=_session_token(request),
    )
    return serialize_user(updated)


@router.put("/settings")
def update_auth_settings(payload: AuthSettingsUpdate, request: Request, session: Session = Depends(get_db)) -> dict:
    require_admin(request)
    settings_row = set_auth_enabled(session, payload.enabled, actor=_current_user(request))
    return {"enabled": settings_row.enabled, "session_ttl_hours": config.settings.auth_session_ttl_hours}


@router.get("/users")
def list_users(request: Request, session: Session = Depends(get_db)) -> list[dict]:
    require_admin(request)
    return [serialize_user(u) for u in session.query(User).order_by(User.username).all()]


@router.post("/users", status_code=201)
def create_user_endpoint(payload: UserCreateRequest, request: Request, session: Session = Depends(get_db)) -> dict:
    require_admin(request)
    user = create_user(session, username=payload.username, password=payload.password, role=payload.role)
    return serialize_user(user)


def _get_user_or_404(session: Session, user_id: str) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Пользователь не найден")
    return user


@router.put("/users/{user_id}")
def update_user_endpoint(user_id: str, payload: UserUpdateRequest, request: Request, session: Session = Depends(get_db)) -> dict:
    require_admin(request)
    user = _get_user_or_404(session, user_id)
    updated = update_user(
        session,
        user,
        username=payload.username,
        password=payload.password,
        role=payload.role,
        is_active=payload.is_active,
    )
    return serialize_user(updated)


@router.delete("/users/{user_id}", status_code=204)
def delete_user_endpoint(user_id: str, request: Request, session: Session = Depends(get_db)) -> None:
    require_admin(request)
    user = _get_user_or_404(session, user_id)
    delete_user(session, user)
