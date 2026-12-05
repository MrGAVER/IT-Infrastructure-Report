"""Схемы сети: иконки, сохранённые схемы, раскладка и состояние групп."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


class DiagramIcon(TimestampMixin, Base):
    """Каталог пользовательских иконок для диаграммы топологии сети — только для случаев, когда
    автогенерации по категории (DeviceCategory.diagram_shape/diagram_color) недостаточно (напр.
    нужен фирменный вид конкретной модели). Хранится как SVG-текст (тот же подход, что
    ReportTemplate.config для JSON) — несколько КБ на иконку, не влияет на объём БД."""

    __tablename__ = "diagram_icons"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    svg_markup: Mapped[str] = mapped_column(Text)


class SavedDiagram(TimestampMixin, Base):
    """Независимая сохранённая диаграмма топологии сети (не синглтон — unique(name), может быть
    несколько диаграмм с разными фильтрами охвата, см. ТЗ раздел 6). scope_filter хранится как
    JSON в Text (тот же подход, что ReportTemplate.config) — портируемость SQLite/PostgreSQL."""

    __tablename__ = "saved_diagrams"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    scope_filter: Mapped[str] = mapped_column(Text)  # JSON: фильтр охвата (структурная единица, VLAN, здание...)
    group_by: Mapped[str] = mapped_column(String(30), default="structural_unit")  # structural_unit|vlan|building|device_category
    collapse_threshold: Mapped[int] = mapped_column(Integer, default=20)
    last_export_format: Mapped[Optional[str]] = mapped_column(String(10))  # drawio|vsdx|svg


class DiagramLayout(TimestampMixin, Base):
    """Раскладка узлов диаграммы — 1:1 к SavedDiagram. Хранится отдельной таблицей (не колонкой
    SavedDiagram), т.к. это часть контракта "перегенерировать граф, сохранив раскладку"
    (POST /diagrams/{id}/regenerate) — раскладка переживает пересборку графа из реестра."""

    __tablename__ = "diagram_layouts"
    # В базе из миграций — UNIQUE-ограничение и отдельный обычный индекс (не один unique-индекс, как давало `unique=True, index=True`);
    # модель описывает ровно это, чтобы схема из миграций и модели совпадали.
    __table_args__ = (Index("ix_diagram_layouts_saved_diagram_id", "saved_diagram_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    saved_diagram_id: Mapped[str] = mapped_column(ForeignKey("saved_diagrams.id", ondelete="CASCADE"), unique=True)
    node_positions: Mapped[str] = mapped_column(Text)  # JSON: {"<device_id|'group:'+group_key>": {"x":..,"y":..}}
    viewport: Mapped[Optional[str]] = mapped_column(Text)  # JSON: {"zoom":..,"pan_x":..,"pan_y":..}
    auto_layout_algorithm: Mapped[str] = mapped_column(String(30), default="hierarchical")


class DiagramGroupState(TimestampMixin, Base):
    """Явное состояние сворачивания одной группы узлов одной диаграммы (1:N к SavedDiagram) — см.
    ТЗ раздел 8. Отсутствие записи для group_key означает "порог ещё не достигнут"; при достижении
    порога и отсутствии явной записи она создаётся с is_collapsed=True, а дальнейший
    regenerate её не перезаписывает (только device_count)."""

    __tablename__ = "diagram_group_states"
    __table_args__ = (UniqueConstraint("saved_diagram_id", "group_key", name="uq_diagram_group_state"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    saved_diagram_id: Mapped[str] = mapped_column(ForeignKey("saved_diagrams.id", ondelete="CASCADE"), index=True)
    group_key: Mapped[str] = mapped_column(String(255))
    is_collapsed: Mapped[bool] = mapped_column(Boolean, default=True)
    device_count: Mapped[int] = mapped_column(Integer, default=0)
    custom_threshold: Mapped[Optional[int]] = mapped_column(Integer)  # NULL — наследует SavedDiagram.collapse_threshold
