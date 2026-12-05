"""Нагрузка на устройствах: операционные системы, виртуальные машины, контейнеры, программные активы и их установки."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


class OperatingSystemCategory(TimestampMixin, Base):
    __tablename__ = "operating_system_categories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    # Явный признак вместо сравнения category.name.casefold() == 'гипервизор' (см.
    # services/validation.validate_hypervisor) — та же мотивация, что у DeviceType.allows_vm_hosting.
    is_hypervisor: Mapped[bool] = mapped_column(Boolean, default=False)


class OperatingSystem(TimestampMixin, Base):
    __tablename__ = "operating_systems"
    __table_args__ = (UniqueConstraint("category_id", "name", "version", name="uq_operating_system_category_name_version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    category_id: Mapped[str] = mapped_column(ForeignKey("operating_system_categories.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    version: Mapped[Optional[str]] = mapped_column(String(255))
    vendor: Mapped[Optional[str]] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)


class VirtualMachine(TimestampMixin, Base):
    __tablename__ = "virtual_machines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    operating_system_id: Mapped[Optional[str]] = mapped_column(ForeignKey("operating_systems.id"), index=True)
    physical_device_id: Mapped[Optional[str]] = mapped_column(ForeignKey("physical_devices.id"), index=True)
    hypervisor_os_id: Mapped[Optional[str]] = mapped_column(ForeignKey("operating_systems.id"), index=True)
    purpose: Mapped[Optional[str]] = mapped_column(Text)
    description: Mapped[Optional[str]] = mapped_column(Text)


class Container(TimestampMixin, Base):
    __tablename__ = "containers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255))
    virtual_machine_id: Mapped[Optional[str]] = mapped_column(ForeignKey("virtual_machines.id"), index=True)
    physical_device_id: Mapped[Optional[str]] = mapped_column(ForeignKey("physical_devices.id"), index=True)
    runtime: Mapped[Optional[str]] = mapped_column(String(100))
    runtime_version: Mapped[Optional[str]] = mapped_column(String(100))
    purpose: Mapped[Optional[str]] = mapped_column(Text)


class SoftwareAsset(TimestampMixin, Base):
    __tablename__ = "software_assets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    category: Mapped[Optional[str]] = mapped_column(String(100))
    vendor: Mapped[Optional[str]] = mapped_column(String(255))
    version: Mapped[Optional[str]] = mapped_column(String(100))
    description: Mapped[Optional[str]] = mapped_column(Text)


class DeployedSoftware(TimestampMixin, Base):
    """Развёрнутый программный актив на устройстве/ВМ (1С, веб-сервер, файловый сервер, AD и т.п.
    — Лист 4 отчёта, столбец «Какие программные активы развёрнуты»). owner_type/owner_id вместо
    прежних отдельных таблиц device_software/vm_software (миграция c4a91e6f2b83, объединены по той
    же причине и тем же паттерном, что уже применён к OpenPort: логически идентичные данные —
    связь «владелец (устройство или ВМ) ↔ запись каталога software_assets + версия» — вводились в
    двух разных формах и хранились в двух отдельных таблицах, отличавшихся только именем FK-
    колонки владельца."""

    __tablename__ = "deployed_software"
    # Индексы создаёт миграция c4a91e6f2b83 (поиск по владельцу и по записи каталога); описаны здесь, чтобы схема совпадала.
    __table_args__ = (
        Index("ix_deployed_software_owner", "owner_type", "owner_id"),
        Index("ix_deployed_software_software_asset_id", "software_asset_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_type: Mapped[str] = mapped_column(String(50))
    owner_id: Mapped[str] = mapped_column(String(36))
    software_asset_id: Mapped[str] = mapped_column(ForeignKey("software_assets.id"))
    version: Mapped[Optional[str]] = mapped_column(String(100))
