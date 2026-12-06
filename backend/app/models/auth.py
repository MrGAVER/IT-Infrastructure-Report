"""Аутентификация: пользователи, сессии, настройки включения."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, validates

from ..services.timeutil import utcnow_naive

from .base import Base, TimestampMixin


def normalize_username(username: str) -> str:
    """Ключ регистронезависимого сравнения имён пользователей: без пробелов по краям, в нижнем регистре.

    str.casefold(), а не SQL lower(): SQLite lower() не умеет в кириллицу, а casefold ещё и сводит «ß» к «ss». Одна функция на
    ключ, который хранит модель, и на поиск в services/auth/users.find_user_by_username."""
    return username.strip().casefold()


class User(TimestampMixin, Base):
    """Учётная запись приложения. Существует независимо от AuthSettings.enabled — учётные записи
    можно завести заранее, пока переключатель ещё выключен (см. services/auth/settings.py), а не только
    после включения аутентификации. password_hash — самоописывающийся формат
    'pbkdf2_sha256$<итерации>$<соль-b64>$<хеш-b64>' (см. services/auth/passwords.hash_password), это
    позволяет поднять число итераций в будущем, не инвалидируя уже существующие пароли (старые
    хеши перевычисляются на следующий успешный вход — services/auth/login.authenticate).

    failed_attempts/locked_until — защита от подбора пароля (см. services/auth/lockout.py и config.settings.auth_max_failed_attempts):
    после серии неудачных попыток учётная запись временно блокируется независимо от того, был ли
    следующий пароль верным.

    username_key — normalize_username(username), уникален в БД: «Admin» и «admin» не уживаются даже при гонке двух запросов
    (проверка в services/auth/users — лишь способ вернуть понятный 409 раньше ошибки базы). Ключ вычисляет сама модель при каждом
    присвоении username, поэтому его нельзя забыть ни в одном пути создания или переименования."""

    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    username: Mapped[str] = mapped_column(String(150), unique=True)
    # casefold может удлинить строку (до трёх символов на символ), поэтому запас относительно username (150)
    username_key: Mapped[str] = mapped_column(String(450), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    @validates("username")
    def _sync_username_key(self, _attribute: str, value: str) -> str:
        self.username_key = normalize_username(value)
        return value


class AuthSession(Base):
    """Активная сессия входа. Хранится ХЕШ токена (sha256), а не сам токен — токен виден клиенту
    только один раз, в ответе на /api/v1/auth/login, и не восстановим из БД (в т.ч. из копии базы). user_agent/ip_address —
    только для отображения администратору списка активных входов (см. GET /auth/sessions), не
    участвуют в проверке подлинности запроса."""

    __tablename__ = "auth_sessions"
    # Уникальность хеша — именованное ограничение, как в миграциях (раньше `unique=True, index=True` давало unique-индекс под другим
    # именем и вечное расхождение схемы из миграций с моделью). Поиск по хешу идёт по индексу этого ограничения.
    __table_args__ = (UniqueConstraint("token_hash", name="uq_auth_sessions_token_hash"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    token_hash: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(255))
    ip_address: Mapped[Optional[str]] = mapped_column(String(64))


class AuthSettings(Base):
    """Синглтон (id зафиксирован строкой 'singleton', ровно одна строка в таблице) — глобальный
    тумблер аутентификации. По умолчанию enabled=False: однопользовательский локальный режим,
    все /api/* открыты без токена, поведение идентично состоянию приложения до этой фичи (см.
    services/auth/gate.py:auth_gate_middleware). Отдельная таблица, а не запись в каком-то общем
    key-value справочнике настроек — на момент написания это единственная серверная настройка,
    заводить ради неё общий механизм преждевременно."""

    __tablename__ = "auth_settings"
    id: Mapped[str] = mapped_column(String(20), primary_key=True, default="singleton")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
