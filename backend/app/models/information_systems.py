"""Информационные системы и их справочники: подразделения, протоколы, источники, организации поддержки, СКЗИ, размещение."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


class SupportOrganization(TimestampMixin, Base):
    __tablename__ = "support_organizations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(500), unique=True)
    short_name: Mapped[Optional[str]] = mapped_column(String(200))
    description: Mapped[Optional[str]] = mapped_column(Text)


class CryptoProtectionMeans(TimestampMixin, Base):
    __tablename__ = "crypto_protection_means"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(500), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    # Средство криптографической защиты — это конкретный экземпляр в реестре оборудования
    # (аппаратный крипто-модуль, сервер с установленным СКЗИ и т.п.), а не только абстрактное
    # название. Nullable: справочник может содержать записи, ещё не привязанные к конкретному
    # устройству (или устройство ещё не заведено в инвентаризации), и уже существующие записи
    # каталога при накатывании миграции этой FK не имеют.
    physical_device_id: Mapped[Optional[str]] = mapped_column(ForeignKey("physical_devices.id"), index=True)


class SupportMethod(TimestampMixin, Base):
    __tablename__ = "support_methods"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    # Способ оказания техподдержки может быть привязан к конкретной организации техподдержки
    # (одна организация — свой набор способов), либо оставаться универсальным (NULL — подходит
    # любой организации). Nullable по той же причине, что и CryptoProtectionMeans.physical_device_id
    # выше: не ломает уже заведённые записи каталога. Согласованность пары "организация ИС ↔
    # способ" при сохранении ИС проверяется в services/validation.validate_support_method_organization.
    support_organization_id: Mapped[Optional[str]] = mapped_column(ForeignKey("support_organizations.id"), index=True)


class PlacementAsset(TimestampMixin, Base):
    """Справочник оборудования, ПО и интерфейсов, на которых может размещаться информационная система;
    применяется там, где конкретное физическое устройство, ВМ или контейнер указать нельзя."""

    __tablename__ = "placement_assets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(500), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)


class ISPlacementAsset(TimestampMixin, Base):
    __tablename__ = "is_placement_assets"
    __table_args__ = (UniqueConstraint("information_system_id", "placement_asset_id", name="uq_is_placement_asset"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    information_system_id: Mapped[str] = mapped_column(ForeignKey("information_systems.id"), index=True)
    placement_asset_id: Mapped[str] = mapped_column(ForeignKey("placement_assets.id"), index=True)


class Department(TimestampMixin, Base):
    __tablename__ = "departments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(500), unique=True)
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("departments.id"))


class InformationSystem(TimestampMixin, Base):
    __tablename__ = "information_systems"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    number: Mapped[Optional[int]] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(500), unique=True)
    type: Mapped[str] = mapped_column(String(100), default="ИС")
    description: Mapped[Optional[str]] = mapped_column(Text)
    purpose: Mapped[Optional[str]] = mapped_column(Text)
    localization: Mapped[Optional[str]] = mapped_column(Text)
    support_organization_id: Mapped[Optional[str]] = mapped_column(ForeignKey("support_organizations.id"), index=True)
    support_method_id: Mapped[Optional[str]] = mapped_column(ForeignKey("support_methods.id"), index=True)
    process_description: Mapped[Optional[str]] = mapped_column(Text)
    siem_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    crypto_protection_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    crypto_protection_description_id: Mapped[Optional[str]] = mapped_column(ForeignKey("crypto_protection_means.id"), index=True)


class ISDepartment(TimestampMixin, Base):
    __tablename__ = "information_system_departments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    information_system_id: Mapped[str] = mapped_column(ForeignKey("information_systems.id"), index=True)
    department_id: Mapped[str] = mapped_column(ForeignKey("departments.id"))


class ProtocolPortCatalog(TimestampMixin, Base):
    __tablename__ = "protocol_port_catalogs"
    __table_args__ = (UniqueConstraint("port", "protocol_type", name="uq_protocol_port_catalog_port_type"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    port: Mapped[int] = mapped_column(Integer)
    protocol_type: Mapped[str] = mapped_column(String(100))
    description: Mapped[Optional[str]] = mapped_column(Text)


class ISProtocol(TimestampMixin, Base):
    """Протокол передачи данных ИС (Лист 1, колонка "Протокол передачи данных").

    protocol/port больше не отдельные колонки (правка "справочник — единственный источник
    правды для порта/протокола", по аналогии с OpenPort, см. миграцию
    b7f2c1e5a904_isprotocol_catalog_required): значения ВСЕГДА читаются join'ом к
    protocol_port_catalogs по protocol_catalog_id (обязателен, NOT NULL) — правка справочника
    сразу отражается на уже сохранённых строках, без их отдельного пересохранения. description —
    отдельное, СВОЁ поле записи (a не справочника): произвольный комментарий пользователя к
    конкретному использованию протокола в этой ИС (см. ISProtocolsListEditor.vue), не путать с
    ProtocolPortCatalog.description (общее техническое описание самого протокола) — reporting/
    показывает оба значения вместе, не выбирая одно вместо другого."""

    __tablename__ = "information_system_protocols"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    information_system_id: Mapped[str] = mapped_column(ForeignKey("information_systems.id"), index=True)
    protocol_catalog_id: Mapped[str] = mapped_column(ForeignKey("protocol_port_catalogs.id"), index=True)
    description: Mapped[Optional[str]] = mapped_column(Text)


class InformationSystemSource(TimestampMixin, Base):
    """Связь ИС с оборудованием/ВМ/контейнером или произвольный IP-источник (source_type: manual,
    device, vm, container) — Лист 1, столбцы "Оборудование..." и "IP-адрес...". Единственная и
    обязательная модель этой связи: четыре прежние отдельные таблицы-связки (information_system_
    devices/vms/containers/ips) удалены (миграция b7f2c1e5a904_isprotocol_catalog_required) вместе
    со всем их поддерживающим кодом — до этого они существовали параллельно как исторический
    fallback для записей ИС, ни разу не пересохранённых через актуальную форму.

    ip_address (раньше — своя колонка, несколько адресов через запятую в одной строке) удалена
    миграцией d8e35a1c7f60: IP-адреса источника (актуально только для source_type="manual" — для
    остальных типов IP берётся из связанного оборудования/ВМ) теперь отдельные строки IPAddress
    с owner_type="information_system_source", owner_id=<id этой записи> — по одному адресу на
    строку, а не через запятую (вопрос 3/5 отчёта по анализу БД, согласовано с заказчиком: "можно
    добавлять несколько полей IP вместо одного текстового поля").

    owner_id (миграция 944bd490d967, п.5 отчёта по анализу БД) заменяет три прежние nullable FK-
    колонки (physical_device_id/virtual_machine_id/container_id — у любой строки была заполнена от
    силы одна, конкретно какая — определялась уже существующим source_type). Тот же приём, что и у
    OpenPort/DeployedSoftware/IPAddress (owner_type/owner_id), только здесь роль owner_type играет
    само поле source_type — заводить для него отдельную колонку было бы чистым дублированием, само
    значение и так однозначно: 'device' → PhysicalDevice, 'vm' → VirtualMachine,
    'container' → Container, 'manual' → owner_id всегда NULL.

    ВАЖНО — семантика владения здесь ОБРАТНАЯ по отношению к тем трём моделям: там владелец
    (устройство/ВМ) владеет дочерней записью и её осиротение при удалении владельца желательно
    (см. _POLYMORPHIC_OWNER_CLEANUP в services/crud/). Здесь ИС лишь ССЫЛАЕТСЯ на оборудование
    как на место размещения — удаление устройства/ВМ/контейнера, на который ссылается хотя бы одна
    строка source, должно быть ЗАБЛОКИРОВАНО (иначе регуляторный отчёт будет описывать размещение
    ИС на уже не существующем оборудовании). Раньше это обеспечивал сам FK на уровне БД; owner_id
    настоящим FK не является (ссылается на одну из трёх разных таблиц в зависимости от source_type
    — единая FK-колонка не может ссылаться на разные таблицы), поэтому защита воссоздана вручную в
    services/crud/deletion.py:assert_deletable() (вызывается из delete_resource; плюс before_delete и триггеры БД, см.
    services/integrity.py) — решение заказчика по итогам рассмотрения архитектурной развилки (убрать защиту было неприемлемо для
    точности отчёта)."""

    __tablename__ = "information_system_sources"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    information_system_id: Mapped[str] = mapped_column(ForeignKey("information_systems.id"), index=True)
    source_type: Mapped[str] = mapped_column(String(30))  # manual, device, vm, container — также играет роль owner_type
    owner_id: Mapped[Optional[str]] = mapped_column(
        String(36), index=True
    )  # id устройства/ВМ/контейнера по source_type; NULL при source_type='manual'. Не настоящий FK — см. докстринг класса
    purpose: Mapped[Optional[str]] = mapped_column(String(500))
    role: Mapped[Optional[str]] = mapped_column(String(255))
    external_interaction: Mapped[bool] = mapped_column(Boolean, default=False)
