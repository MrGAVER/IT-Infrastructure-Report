"""Сетевая логика: IP-адреса, VLAN и домены VLAN, подключения между портами, правила согласования портов."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


class IPAddress(TimestampMixin, Base):
    """IP-адрес владельца — интерфейс устройства, ВМ или источник ИС (owner_type/owner_id, тот же
    паттерн, что уже применён к OpenPort/DeployedSoftware). Объединяет прежние отдельные таблицы
    interface_ips/vm_ips и IP-адрес(а) InformationSystemSource (миграция d8e35a1c7f60, вопросы
    1/3/5 отчёта по анализу БД — согласовано с заказчиком): все три случая хранили идентичный по
    смыслу набор данных «IP-адрес + необязательные префикс/назначение/признак IP администрирования
    у конкретного владельца», отличаясь только именем FK-колонки владельца (для interface_ips/
    vm_ips) или тем, что раньше несколько IP одного источника ИС хранились одной строкой через
    запятую в единственном текстовом поле (для information_system_sources.ip_address) — теперь
    каждый IP-адрес источника ИС тоже отдельная строка (owner_type="information_system_source",
    owner_id=<id строки InformationSystemSource>), что вместе с этим и даёт заказчику несколько
    отдельных полей ввода IP вместо одного текстового.

    Container.management_ip НЕ перенесён сюда: подтверждено, что поле не редактировалось ни через
    один UI (см. комментарий в ContainerFormModal.vue "у контейнера нет своего IP на уровне
    отчёта") — мёртвая колонка, удалена той же миграцией, а не активирована задним числом."""

    __tablename__ = "ip_addresses"
    # Индекс по владельцу создаёт миграция d8e35a1c7f60; описан здесь, чтобы схема из миграций и модель совпадали.
    __table_args__ = (Index("ix_ip_addresses_owner", "owner_type", "owner_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_type: Mapped[str] = mapped_column(String(50))
    owner_id: Mapped[str] = mapped_column(String(36))
    ip_address: Mapped[str] = mapped_column(String(64), index=True)
    prefix_length: Mapped[Optional[int]] = mapped_column(Integer)
    purpose: Mapped[Optional[str]] = mapped_column(String(255))
    is_management: Mapped[bool] = mapped_column(Boolean, default=False)


class VLANDomain(TimestampMixin, Base):
    __tablename__ = "vlan_domains"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    source_device_id: Mapped[Optional[str]] = mapped_column(ForeignKey("physical_devices.id"), index=True)
    auto_sync: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class VLANDomainDevice(TimestampMixin, Base):
    __tablename__ = "vlan_domain_devices"
    __table_args__ = (UniqueConstraint("domain_id", "physical_device_id", name="uq_vlan_domain_device"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    domain_id: Mapped[str] = mapped_column(ForeignKey("vlan_domains.id"), index=True)
    physical_device_id: Mapped[str] = mapped_column(ForeignKey("physical_devices.id"), index=True)


class VLAN(TimestampMixin, Base):
    __tablename__ = "vlans"
    __table_args__ = (UniqueConstraint("domain_id", "vlan_id", name="uq_vlan_domain_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    vlan_id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)
    domain_id: Mapped[Optional[str]] = mapped_column(ForeignKey("vlan_domains.id"), index=True)


class DeviceTypeVLAN(TimestampMixin, Base):
    __tablename__ = "device_type_vlans"
    __table_args__ = (UniqueConstraint("device_type_id", "vlan_id", name="uq_device_type_vlan"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    device_type_id: Mapped[str] = mapped_column(ForeignKey("device_types.id"), index=True)
    vlan_id: Mapped[str] = mapped_column(ForeignKey("vlans.id"), index=True)


class PhysicalDeviceVLAN(TimestampMixin, Base):
    __tablename__ = "physical_device_vlans"
    __table_args__ = (
        UniqueConstraint("physical_device_id", "vlan_id", name="uq_physical_device_vlan"),
        # Имя индекса — как в миграциях (`index=True` дало бы ix_physical_device_vlans_physical_device_id): так схема совпадает.
        Index("ix_physical_device_vlans_device_id", "physical_device_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    physical_device_id: Mapped[str] = mapped_column(ForeignKey("physical_devices.id"))
    vlan_id: Mapped[str] = mapped_column(ForeignKey("vlans.id"), index=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64))
    prefix_length: Mapped[Optional[int]] = mapped_column(Integer)
    is_management: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)


class InterfaceVLAN(TimestampMixin, Base):
    __tablename__ = "interface_vlans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    interface_id: Mapped[str] = mapped_column(ForeignKey("device_interfaces.id"), index=True)
    vlan_id: Mapped[str] = mapped_column(ForeignKey("vlans.id"), index=True)
    mode: Mapped[Optional[str]] = mapped_column(String(30))


class Connection(TimestampMixin, Base):
    __tablename__ = "connections"
    # Порт не соединяется сам с собой: раньше это проверял только services/validation.py:validate_connection, а БД принимала такую запись
    # (миграция c4a9e2d7b185). CHECK — последний рубеж; понятное 422 по-прежнему отдаёт validate_connection.
    # Второе правило — «порт участвует не более чем в одном АКТИВНОМ подключении». Два частичных уникальных индекса (миграция e3b7a15c9d42)
    # держат его для одной роли: порт не бывает источником двух активных подключений и назначением двух активных. Неактивные (архивные)
    # подключения индекс не видит. Колонка is_active NOT NULL, поэтому предикат `is_active` — то же, что `is_active IS NOT FALSE` в
    # validate_connection, и одинаково работает в SQLite и PostgreSQL. Случай «источник в одном подключении, назначение в другом» индексом
    # по одной колонке не выразить: его закрывают validate_connection и блокировка строк портов (validation.lock_interfaces) — только на
    # PostgreSQL: на SQLite блокировки строк нет, и этот кросс-ролевой случай при одновременных запросах не защищён
    # (docs/known-limitations.md, «Известные
    # ограничения»). Индексы не откладываются до конца транзакции, поэтому обмен соседями в форме устройства
    # (services/interface_connections.py) на время применения плана выключает переставляемые подключения.
    __table_args__ = (
        CheckConstraint("source_interface_id <> destination_interface_id", name="ck_connections_distinct_ports"),
        Index(
            "uq_connections_source_active",
            "source_interface_id",
            unique=True,
            sqlite_where=text("is_active"),
            postgresql_where=text("is_active"),
        ),
        Index(
            "uq_connections_destination_active",
            "destination_interface_id",
            unique=True,
            sqlite_where=text("is_active"),
            postgresql_where=text("is_active"),
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    source_interface_id: Mapped[str] = mapped_column(ForeignKey("device_interfaces.id"), index=True)
    destination_interface_id: Mapped[str] = mapped_column(ForeignKey("device_interfaces.id"), index=True)
    connection_type_id: Mapped[str] = mapped_column(ForeignKey("connection_types.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    # Подпись расхождения конфигурации портов (роль, режим, VLAN), которое пользователь одобрил как
    # допустимое (см. services/port_config.py). Хранится не булевым флагом, а описанием того, чем
    # именно различаются порты «источник > назначение», на момент одобрения: стоит изменить роль,
    # режим или набор VLAN любого из двух портов (или переставить их местами) — подпись перестаёт
    # совпадать с текущей, и расхождение снова требует проверки. Пишется только эндпоинтами
    # одобрения (services/connection_review.py) — из generic CRUD исключена, см.
    # crud.allowed_columns. Длина 255: подпись с режимом и отпечатками VLAN доходит до ~95 символов.
    port_config_approved_signature: Mapped[Optional[str]] = mapped_column(String(255))


class ConnectionType(TimestampMixin, Base):
    __tablename__ = "connection_types"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)


class PortSyncRule(TimestampMixin, Base):
    """Правило автоматического согласования данных порта с портом на другом конце подключения
    (services/port_sync_rules.py — логика, services/port_sync_store.py — хранение).

    Правило — шаблон над парой «целевой порт ← порт-источник»: условия на каждый порт (роль, режим,
    состояние VLAN), отношение между ними, действие (auto / manual / ignore) и то, что целевой порт
    берёт у источника. Значения — короткие строки из фиксированных перечней, которые проверяет
    rule_from_payload(); отдельных справочников под них нет.

    code заполнен только у СТАНДАРТНЫХ правил (устойчивый идентификатор из DEFAULT_RULES): по нему
    правило находится при сбросе к стандартному и не дублируется при стартовом заполнении.
    Стандартное правило можно менять и отключать, но не удалять."""

    __tablename__ = "port_sync_rules"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    code: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(10), default="auto", nullable=False)  # auto | manual | ignore
    target_role: Mapped[str] = mapped_column(String(20), default="any", nullable=False)
    target_mode: Mapped[str] = mapped_column(String(10), default="any", nullable=False)
    target_vlans: Mapped[str] = mapped_column(String(10), default="any", nullable=False)  # any | none | set | all
    source_role: Mapped[str] = mapped_column(String(20), default="any", nullable=False)
    source_mode: Mapped[str] = mapped_column(String(10), default="any", nullable=False)
    source_vlans: Mapped[str] = mapped_column(String(10), default="any", nullable=False)
    rel_role: Mapped[str] = mapped_column(String(10), default="any", nullable=False)  # any | same | differs
    rel_mode: Mapped[str] = mapped_column(String(10), default="any", nullable=False)
    rel_vlans: Mapped[str] = mapped_column(String(10), default="any", nullable=False)
    apply_role: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    apply_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    vlan_policy: Mapped[str] = mapped_column(String(10), default="keep", nullable=False)  # keep | copy | adapt
