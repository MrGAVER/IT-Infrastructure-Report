"""Служебные таблицы приложения: пользовательские настройки и отметки о посеве справочников."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..services.timeutil import utcnow_naive

from .base import Base


class AppPreference(Base):
    """Серверная настройка интерфейса (раньше жила в localStorage браузера — тема, название организации,
    размеры страниц списков, порог сворачивания блока «VLAN устройства»). Общий key-value, а не по таблице на
    настройку: настроек стало несколько, и они одного рода — небольшие значения отображения.

    owner — чьё это значение: 'global' (общее для всех: название организации) или 'user:<id пользователя>'
    (личное). При выключенной аутентификации пользователей нет, и личные настройки на сервере не хранятся —
    остаются в localStorage браузера (frontend-vue/src/stores/preferences.ts). Внешнего ключа на users нет,
    потому что owner бывает не только пользователем; записи удалённого пользователя убирает
    services/preferences.delete_user_preferences. Строки с owner='anonymous' (их создавала версия 2.136–2.138,
    пока личные настройки без аутентификации хранились на сервере) больше не читаются и безвредны.

    value — JSON-текст (как ReportTemplate.config: портируемость SQLite/PostgreSQL). Допустимые ключи и
    формы значений проверяет слой схем (schemas.UserPreferencesUpdate / GlobalPreferencesUpdate), а не БД."""

    __tablename__ = "app_preferences"
    owner: Mapped[str] = mapped_column(String(50), primary_key=True)
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class CatalogSeedMarker(Base):
    """Отметка «стартовые значения справочников уже заведены» (см. services/catalogs.py:
    seed_defaults). Без неё каждый запуск приложения заново добавлял стандартные записи, которые
    администратор удалил или переименовал. name — идентификатор набора значений с версией
    (например 'default_catalogs.v1'): новые стандартные значения вводятся новым набором с новым
    именем, поэтому ранее удалённые записи старого набора не возвращаются."""

    __tablename__ = "catalog_seed_markers"
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive)
