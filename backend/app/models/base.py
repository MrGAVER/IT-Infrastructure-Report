"""Основа моделей: декларативная база и миксин с временными метками."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    DateTime,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from ..services.timeutil import utcnow_naive


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
