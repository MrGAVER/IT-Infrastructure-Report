"""Шаблоны конструктора отчётов и их версии."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import (
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


class ReportTemplate(TimestampMixin, Base):
    """Пользовательский шаблон произвольного отчёта (конструктор отчётов).

    Вся структура отчёта (листы/блоки, колонки, фильтры, параметры) хранится одним JSON-документом
    в config, а не отдельными таблицами: набор допустимых полей и связей выводится динамически из
    MODEL_MAP (см. services/report_meta.py), поэтому жёсткая реляционная схема под конструктор
    неизбежно дублировала бы её и требовала бы миграции при каждом новом типе колонки. Формат JSON
    описан в services/report_engine.py.
    """

    __tablename__ = "report_templates"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    format: Mapped[str] = mapped_column(String(10), default="xlsx")  # xlsx | docx
    config: Mapped[str] = mapped_column(Text)  # JSON: sheets/blocks, колонки, фильтры, параметры


class ReportTemplateVersion(TimestampMixin, Base):
    """Снимок состояния ReportTemplate, сохранённый непосредственно перед тем, как оно было
    заменено (обновление шаблона или восстановление другой версии). Раньше PUT
    /report-templates/{id} просто перезаписывал config — случайное сохранение стирало предыдущую
    версию без возможности отката."""

    __tablename__ = "report_template_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    report_template_id: Mapped[str] = mapped_column(ForeignKey("report_templates.id"), index=True)
    version_number: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)
    format: Mapped[str] = mapped_column(String(10))
    config: Mapped[str] = mapped_column(Text)
