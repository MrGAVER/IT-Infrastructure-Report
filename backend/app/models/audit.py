"""Журнал аудита, его настройки и одобрения проблем проверки данных."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..services.timeutil import utcnow_naive

from .base import Base, TimestampMixin


class ConsistencyApproval(TimestampMixin, Base):
    """Одобренная проблема проверки данных: человек признал находку допустимой (общий адрес VRRP, намеренный повтор имени).

    Привязана к отпечатку находки (services/consistency/model.py: Finding.fingerprint), а не к строке реестра: у большинства находок
    нет «своей» записи. Снимок (имя, текст) хранится на случай, когда объекта уже нет, а одобрение осталось. created_at — когда одобрено.
    """

    __tablename__ = "consistency_approvals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    rule: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(100))
    entity_id: Mapped[str] = mapped_column(String(255))
    entity_name: Mapped[str] = mapped_column(String(500))
    message: Mapped[str] = mapped_column(Text)
    comment: Mapped[Optional[str]] = mapped_column(Text)
    approved_by: Mapped[Optional[str]] = mapped_column(String(150))


class AuditLog(TimestampMixin, Base):
    __tablename__ = "audit_log"
    # Журнал только растёт, а экран читает его страницами «новые сверху» (services/audit_query.py).
    # Без индекса по (created_at, id) каждая страница сортировала бы всю таблицу; индексы по
    # action и entity_type обслуживают фильтры, счётчики по действию и список разделов.
    __table_args__ = (
        Index("ix_audit_log_created_at_id", "created_at", "id"),
        Index("ix_audit_log_action", "action"),
        Index("ix_audit_log_entity_type", "entity_type"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    entity_type: Mapped[str] = mapped_column(String(100))
    entity_id: Mapped[str] = mapped_column(String(36))
    action: Mapped[str] = mapped_column(String(50))
    details: Mapped[Optional[str]] = mapped_column(Text)
    # Кто совершил действие (см. services/actor_context.py). actor_id — без внешнего ключа: журнал —
    # офлайн-архив, и запись должна пережить удаление учётной записи; поэтому же рядом хранится
    # actor_username. Все три поля пусты у записей, сделанных до появления этих колонок, и у действий
    # без аутентификации (actor_ip при этом известен).
    actor_id: Mapped[Optional[str]] = mapped_column(String(36))
    actor_username: Mapped[Optional[str]] = mapped_column(String(150))
    actor_ip: Mapped[Optional[str]] = mapped_column(String(64))
    # Всё удалённое каскадом, JSON (services/deletion_snapshot.py). deferred: бывает в сотни килобайт, в списки журнала не входит.
    snapshot: Mapped[Optional[str]] = mapped_column(Text, deferred=True)


class AuditSettings(Base):
    """Синглтон (id 'singleton') — политика хранения журнала аудита.

    retention_days — срок хранения в днях, который администратор задал в форме «Настройки аудита»: записи старше удаляются
    (services/audit_retention.py), 0 — не удалять. NULL — в форме не задавалось, действует значение по умолчанию из окружения
    (config.settings.audit_retention_days, а там по умолчанию 0): различие NULL и 0 позволяет «сбросить к умолчанию»
    и не терять смысл переменной.
    last_cleanup_at — когда очистка по сроку последний раз довела дело до конца; от неё считается «не чаще раза в сутки».
    Строка создаётся при первой записи (чтение без строки возвращает умолчания), как у AuthSettings; отдельная таблица, а не ключ
    AppPreference: настройки интерфейса читает любая роль (GET /preferences), а эти — только администратор."""

    __tablename__ = "audit_settings"
    __table_args__ = (
        CheckConstraint("retention_days IS NULL OR retention_days >= 0", name="ck_audit_settings_retention_days_non_negative"),
    )
    id: Mapped[str] = mapped_column(String(20), primary_key=True, default="singleton")
    retention_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_cleanup_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
