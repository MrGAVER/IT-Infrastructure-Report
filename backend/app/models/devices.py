"""Физические устройства и справочники, на которые они ссылаются: категории, типы, производители, модели, встроенные ОС, стеки."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Optional

from sqlalchemy import (
    Boolean,
    Date,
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


class DeviceCategory(TimestampMixin, Base):
    """Иерархическая категория типов устройств (тот же паттерн, что OperatingSystemCategory/
    StructuralUnit: parent_id, подкатегории заводятся администратором обычным CRUD, без изменения
    схемы). diagram_shape/diagram_color — базовый визуальный стиль для автогенерации иконки узла
    на диаграмме топологии сети; оба поля nullable и наследуются от ближайшего предка по parent_id,
    у которого они заданы (см. services/diagram_icons.resolve_style) — так подкатегориям, которым
    не нужен собственный визуальный стиль, не приходится его дублировать."""

    __tablename__ = "device_categories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("device_categories.id"), index=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    diagram_shape: Mapped[Optional[str]] = mapped_column(String(30))  # server|switch|firewall|workstation|peripheral|generic
    diagram_color: Mapped[Optional[str]] = mapped_column(String(20))  # HEX, напр. '#4f7cff'


class DeviceType(TimestampMixin, Base):
    __tablename__ = "device_types"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    # Явный признак вместо сравнения строк ('сервер'/'storage' и т.п. в имени, см.
    # services/validation.validate_vm_host) — переименование типа устройства в справочнике
    # больше не ломает молча правило "на чём можно разместить VM". Проставляется при создании
    # стандартных записей (services/catalogs.py) и редактируется как обычное поле через CRUD.
    allows_vm_hosting: Mapped[bool] = mapped_column(Boolean, default=False)
    # Обязательное поле (см. services/catalogs._seed_device_types и миграцию 2 диаграммы топологии
    # сети) — используется для автогенерации иконки узла (форма/цвет наследуются от категории).
    category_id: Mapped[str] = mapped_column(ForeignKey("device_categories.id"), index=True)


class Manufacturer(TimestampMixin, Base):
    __tablename__ = "manufacturers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)


class DeviceModel(TimestampMixin, Base):
    __tablename__ = "device_models"
    __table_args__ = (UniqueConstraint("manufacturer_id", "device_type_id", "model", name="uq_device_model_manufacturer_type_model"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    manufacturer_id: Mapped[str] = mapped_column(ForeignKey("manufacturers.id"), index=True)
    device_type_id: Mapped[str] = mapped_column(ForeignKey("device_types.id"), index=True)
    model: Mapped[str] = mapped_column(String(255))
    # Ручное переопределение автогенерируемой иконки для ВСЕХ устройств этой модели (раздел 4.3
    # ТЗ диаграммы топологии сети). Приоритет ниже, чем PhysicalDevice.diagram_icon_id.
    diagram_icon_id: Mapped[Optional[str]] = mapped_column(ForeignKey("diagram_icons.id"), index=True)


class EmbeddedOperatingSystem(TimestampMixin, Base):
    __tablename__ = "embedded_operating_systems"
    __table_args__ = (UniqueConstraint("name", "version", name="uq_embedded_os_name_version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255))
    version: Mapped[Optional[str]] = mapped_column(String(255))
    vendor: Mapped[Optional[str]] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)


_RACK_SLOT_FILLED = "rack_id IS NOT NULL AND rack_position IS NOT NULL AND rack_position <> ''"


class PhysicalDevice(TimestampMixin, Base):
    __tablename__ = "physical_devices"
    # Слот в стойке (стойка + позиция) занимает не более одного устройства. Раньше это проверялось только
    # кодом «проверил, потом записал», и два параллельных запроса создали бы два устройства в одном слоте.
    # Индекс частичный: устройства без стойки или без позиции ограничением не затрагиваются (миграция
    # b5d2f8a1c673). Переназначение занятого слота делает services/crud/validators.py:_release_rack_slot.
    __table_args__ = (
        Index(
            "uq_device_rack_slot",
            "rack_id",
            "rack_position",
            unique=True,
            sqlite_where=text(_RACK_SLOT_FILLED),
            postgresql_where=text(_RACK_SLOT_FILLED),
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    device_type_id: Mapped[str] = mapped_column(ForeignKey("device_types.id"), index=True)
    manufacturer_id: Mapped[Optional[str]] = mapped_column(ForeignKey("manufacturers.id"), index=True)
    model_id: Mapped[Optional[str]] = mapped_column(ForeignKey("device_models.id"), index=True)
    # НЕ уникален: серийные номера разных производителей совпадают (миграция b3f7a1d95c24 сняла ограничение). Проверок
    # дублей нет сознательно; составное «производитель + серийный номер» — отдельное решение владельца продукта.
    serial_number: Mapped[str] = mapped_column(String(255))
    system_name: Mapped[Optional[str]] = mapped_column(String(255), index=True)
    operating_system_id: Mapped[Optional[str]] = mapped_column(ForeignKey("operating_systems.id"), index=True)
    embedded_os_id: Mapped[Optional[str]] = mapped_column(ForeignKey("embedded_operating_systems.id"), index=True)
    siem_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    building_id: Mapped[Optional[str]] = mapped_column(ForeignKey("buildings.id"), index=True)
    room_id: Mapped[Optional[str]] = mapped_column(ForeignKey("rooms.id"), index=True)
    rack_id: Mapped[Optional[str]] = mapped_column(ForeignKey("racks.id"), index=True)
    rack_position: Mapped[Optional[str]] = mapped_column(String(50))
    description: Mapped[Optional[str]] = mapped_column(Text)
    # Ручное переопределение автогенерируемой иконки для ЭТОГО конкретного устройства (раздел 4.3
    # ТЗ диаграммы топологии сети). Приоритет выше, чем DeviceModel.diagram_icon_id.
    diagram_icon_id: Mapped[Optional[str]] = mapped_column(ForeignKey("diagram_icons.id"), index=True)
    # Необязательный блок "Сертификат ОАЦ" — заполняется, если устройство реализует
    # сертифицированное средство криптографической защиты (см. CryptoProtectionMeans.
    # physical_device_id выше). Оба поля nullable и независимы друг от друга: пара
    # "заполнено/не заполнено" не проверяется — карточка устройства не обязана иметь сертификат.
    oac_certificate_number: Mapped[Optional[str]] = mapped_column(String(255))
    oac_certificate_registry_date: Mapped[Optional[date]] = mapped_column(Date)


class DeviceStack(TimestampMixin, Base):
    """Пункт 5 правки "создание физического устройства": стек физических устройств (например,
    стек коммутаторов) — логическая группа, физически соединённая между собой через указанные
    порты. Само межстековое кабелирование НЕ дублируется отдельной моделью — это обычные
    Connection (см. класс ниже) между интерфейсами устройств-участников: "стековые" среди них —
    это просто те, у которых ОБА конца принадлежат участникам ОДНОГО стека (см.
    services/crud/:stack_detail — вычисляется на лету, а не хранится отдельным флагом, чтобы
    не рассинхронизироваться при добавлении/удалении обычных Connection в обход стека)."""

    __tablename__ = "device_stacks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)


class DeviceStackMember(TimestampMixin, Base):
    """Членство устройства в стеке. UniqueConstraint только на physical_device_id (не на паре
    stack_id+physical_device_id) — намеренно: устройство физически может состоять максимум в
    ОДНОМ стеке одновременно, в отличие от, например, VLANDomainDevice, где участие в НЕСКОЛЬКИХ
    доменов — обычный случай."""

    __tablename__ = "device_stack_members"
    __table_args__ = (UniqueConstraint("physical_device_id", name="uq_device_stack_member_device"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    stack_id: Mapped[str] = mapped_column(ForeignKey("device_stacks.id"), index=True)
    physical_device_id: Mapped[str] = mapped_column(ForeignKey("physical_devices.id"), index=True)
    # Позиция участника в стеке (1, 2, 3...) — соответствует физическому "stack member ID" на
    # реальном оборудовании (напр. `show switch` на Cisco). Не участвует ни в какой валидации
    # уникальности внутри стека: два участника с одинаковой позицией — это на совести того, кто
    # заполняет форму, а не то, что стоит блокировать (иногда позиции временно задваивают при
    # физической замене одного члена стека на другой).
    position: Mapped[int] = mapped_column(Integer, default=1)


class DeviceStackVLAN(TimestampMixin, Base):
    """Общая настройка VLAN стека (кластера): один IP-адрес, префикс и признак «Управление» на VLAN для ВСЕХ
    устройств стека. Строка есть — настройка «задана»: значения записаны каждому участнику (PhysicalDeviceVLAN) и у
    участников не редактируются по отдельности (services/device_stack_vlans.py:assert_device_vlan_editable); новый
    участник получает их при добавлении в стек. Источник значений — эта строка, а копии на устройствах нужны отчётам,
    управляющим адресам и диаграмме, которые читают PhysicalDeviceVLAN.

    stack_id с ondelete CASCADE — настройка принадлежит стеку; vlan_id без каскада: VLAN, заданный стеку, нельзя
    удалить, пока настройка не снята (ресурс зарегистрирован в registry.MODEL_MAP только для этой проверки и
    сообщений, запись через generic CRUD закрыта — registry.READONLY_RESOURCES)."""

    __tablename__ = "device_stack_vlans"
    __table_args__ = (UniqueConstraint("stack_id", "vlan_id", name="uq_device_stack_vlan"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    stack_id: Mapped[str] = mapped_column(ForeignKey("device_stacks.id", ondelete="CASCADE"), index=True)
    vlan_id: Mapped[str] = mapped_column(ForeignKey("vlans.id"), index=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64))
    prefix_length: Mapped[Optional[int]] = mapped_column(Integer)
    is_management: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
