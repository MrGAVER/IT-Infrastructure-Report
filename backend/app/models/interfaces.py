"""Порты устройств и всё, что на них висит: подинтерфейсы, группы портов, типы и скорости, открытые порты."""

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
    false,
    func,
    select,
)
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin


def _next_interface_sort_order(context) -> int:
    """Позиция нового порта в конце списка портов его устройства. Нужна только для портов, созданных НЕ через
    sync_interfaces (тот задаёт sort_order явно индексом элемента): без неё такой порт получил бы 0 и оказался бы
    в начале списка. Несколько новых портов одного устройства в одном flush получат одинаковое значение — порядок
    между ними тогда определяют created_at и id (см. сортировку чтения)."""
    device_id = context.get_current_parameters().get("physical_device_id")
    position = context.connection.execute(
        select(func.coalesce(func.max(DeviceInterface.sort_order), -1) + 1).where(DeviceInterface.physical_device_id == device_id)
    ).scalar()
    return int(position or 0)


class DeviceInterface(TimestampMixin, Base):
    __tablename__ = "device_interfaces"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    physical_device_id: Mapped[str] = mapped_column(ForeignKey("physical_devices.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    interface_type_id: Mapped[Optional[str]] = mapped_column(ForeignKey("interface_types.id"), index=True)
    mac_address: Mapped[Optional[str]] = mapped_column(String(64))
    speed_id: Mapped[Optional[str]] = mapped_column(ForeignKey("interface_speeds.id"), index=True)
    is_management: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_data_transfer: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    # 'access' | 'trunk' — режим порта (п.1.4.3.2 / фикс п.1.3.9). Хранится на самом интерфейсе, а
    # не выводится из InterfaceVLAN.mode: при 0 назначенных VLAN на интерфейсе нет ни одной связи
    # interface_vlans, из которой можно было бы восстановить режим при следующей загрузке — без
    # этого поля access-порт без VLAN после сохранения и перезагрузки формы молча превращался в
    # trunk (см. миграцию 5b5ea0e81d32 для бэкфилла существующих данных).
    vlan_mode: Mapped[str] = mapped_column(String(10), default="trunk", server_default="trunk", nullable=False)
    # Галочка «Все VLAN» (только trunk): порт несёт ВСЕ VLAN, доступные его устройству (VLAN типа ∪ VLAN
    # устройства), — и те, что появятся позже. Это отдельный сохраняемый признак, а не вывод из числа
    # выбранных VLAN: набор из всех VLAN, выбранных вручную, «Все VLAN» не включает. Связи interface_vlans
    # при этом по-прежнему материализованы (отчёты, диаграмма и подключения читают их), а
    # services/port_all_vlans.py приводит их в соответствие, когда набор доступных VLAN устройства меняется.
    all_vlans: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    # Группа портов (InterfaceGroup): параметры группы (режим порта/VLAN, общий IP, открытые
    # порты) записываются в сам порт при каждом сохранении (см. services/crud/:
    # _apply_group_to_interface), поэтому отчёты, диаграммы и подключения по-прежнему читают
    # итоговые значения порта и о группах ничего не знают. SET NULL: удаление группы не удаляет
    # порты и не стирает уже записанные в них значения.
    group_id: Mapped[Optional[str]] = mapped_column(ForeignKey("interface_groups.id", ondelete="SET NULL"), index=True)
    # Позиция порта среди портов своего устройства (0, 1, …): порядок, в котором порты показаны в форме устройства и
    # который пользователь меняет стрелками. sync_interfaces записывает индекс элемента payload; чтение сортирует по
    # (sort_order, created_at, id). Только порядок показа — на смысл данных порта не влияет.
    sort_order: Mapped[int] = mapped_column(Integer, default=_next_interface_sort_order, server_default="0", nullable=False)


class DeviceSubinterface(TimestampMixin, Base):
    """Подинтерфейс физического порта устройства — логический интерфейс на одном VLAN со своими IP,
    открытыми портами и флагами роли (как у маршрутизаторов и межсетевых экранов: на одном порту
    несколько подинтерфейсов `Gi0/0.10`, `Gi0/0.20`, каждый со своим VLAN ID и адресом).

    Отдельная таблица, а не строки device_interfaces с parent_id: подинтерфейс — не физический
    порт, у него нет кабеля, подключения к соседу, группы портов и режима access/trunk, и все
    существующие потребители device_interfaces (Лист 2/3 отчёта, диаграмма, подключения, сверка
    портов, каскад режима порта) должны продолжать видеть только физические порты. Физическое
    подключение подинтерфейса — это подключение его родителя-порта.

    IP-адреса и открытые порты — те же полиморфные IPAddress/OpenPort, но с
    owner_type=DEVICE_SUBINTERFACE (constants.OwnerType). FK parent_interface_id с ondelete CASCADE:
    у подинтерфейса нет своего пути удаления через generic CRUD (ресурс не зарегистрирован в
    MODEL_MAP), он уходит вместе с портом или через PUT /devices/{id}/interfaces; полиморфные строки
    при этом удаляет services/subinterfaces.py:purge_subinterfaces (без FK они сами не каскадируются).

    vlan_id — запись справочника VLAN (vlans.id), разрешённая устройству так же, как VLAN порта
    (тип устройства ∪ VLAN самого устройства); без ondelete — VLAN, на котором есть подинтерфейс,
    удалить нельзя.

    Уникальность (имя в пределах устройства; VLAN в пределах родителя — два подинтерфейса одного
    порта на одном VLAN ID бессмысленны) проверяет services/subinterfaces.py, а не ограничения БД:
    форма сохраняет устройство целиком, и обмен VLAN или именами между двумя подинтерфейсами одним
    запросом — законная правка, которую построчные UNIQUE-ограничения отвергли бы на промежуточном
    состоянии, не допускающем отложенной проверки на SQLite."""

    __tablename__ = "device_subinterfaces"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    parent_interface_id: Mapped[str] = mapped_column(ForeignKey("device_interfaces.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    vlan_id: Mapped[str] = mapped_column(ForeignKey("vlans.id"), index=True)
    is_management: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_data_transfer: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)


class InterfaceGroup(TimestampMixin, Base):
    """Группа портов одного физического устройства с общими параметрами, которые задаются один раз
    и применяются ко всем портам группы (правка формы устройства, п.4: не дублировать одинаковые
    режим порта, IP-адрес и открытые порты у десятков портов).

    Каждый параметр «управляется» группой только если задан: vlan_mode IS NOT NULL — группа
    задаёт режим порта и набор VLAN (interface_group_vlans); есть хотя бы одна строка
    interface_group_ips — группа задаёт ПОЛНЫЙ список общих IP-адресов портов (адрес, префикс и
    назначение каждого; один адрес или несколько, без диапазонов); manage_open_ports — группа задаёт
    полный список открытых портов (interface_group_open_ports). Незаданные параметры порты
    группы продолжают хранить каждый свои.

    Значения материализуются в порты (VLAN-связи, IPAddress, OpenPort самого порта), а не
    вычисляются на лету при чтении — так все существующие потребители данных порта (Лист 3
    отчёта, диаграмма, экспорт) не нужно менять.

    FK physical_device_id с ondelete CASCADE: у группы нет своего пути удаления через generic CRUD
    (ресурс не зарегистрирован в MODEL_MAP), группы уходят вместе с устройством или через
    PUT /devices/{id}/interfaces."""

    __tablename__ = "interface_groups"
    __table_args__ = (UniqueConstraint("physical_device_id", "name", name="uq_interface_groups_device_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    physical_device_id: Mapped[str] = mapped_column(ForeignKey("physical_devices.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    vlan_mode: Mapped[Optional[str]] = mapped_column(String(10))
    # «Все VLAN» группы (только trunk при заданном vlan_mode): как DeviceInterface.all_vlans, но для всех
    # портов группы — каждому порту записывается и сам признак, и все доступные его устройству VLAN.
    all_vlans: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    manage_open_ports: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Группа задаёт полный список подинтерфейсов своих портов (interface_group_subinterfaces): каждому порту группы
    # записываются подинтерфейсы `<порт>.<номер VLAN>` с общими IP и открытыми портами, лишние подинтерфейсы порта
    # удаляются — как manage_open_ports для открытых портов. Без признака подинтерфейсы портов группа не трогает.
    manage_subinterfaces: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)


class InterfaceGroupVLAN(TimestampMixin, Base):
    """VLAN, которые группа портов назначает своим портам (используется, когда у группы задан
    vlan_mode). CASCADE по vlan_id: удаление VLAN убирает его из определения группы; если VLAN
    уже записан в порты группы, удаление и так блокируется существующими связями interface_vlans."""

    __tablename__ = "interface_group_vlans"
    __table_args__ = (UniqueConstraint("group_id", "vlan_id", name="uq_interface_group_vlans_group_vlan"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("interface_groups.id", ondelete="CASCADE"), index=True)
    vlan_id: Mapped[str] = mapped_column(ForeignKey("vlans.id", ondelete="CASCADE"), index=True)


class InterfaceGroupIP(TimestampMixin, Base):
    """Общий IP-адрес группы портов: группа с хотя бы одним таким адресом записывает ВСЕ свои адреса в IP
    каждого порта (IPAddress самого порта, с префиксом и назначением), лишние IP порта удаляются — как
    manage_open_ports для открытых портов. Адрес в пределах группы уникален (проверяет
    services/crud/interface_groups.py). Отдельная таблица с настоящим FK, а не полиморфный ip_addresses:
    у группы нет owner_type/owner_id, и шаблон не должен попадать в общие списки IP реестра. Заменила прежние
    колонки interface_groups.ip_address/prefix_length/ip_purpose (один адрес на группу)."""

    __tablename__ = "interface_group_ips"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("interface_groups.id", ondelete="CASCADE"), index=True)
    ip_address: Mapped[str] = mapped_column(String(64))
    prefix_length: Mapped[Optional[int]] = mapped_column(Integer)
    purpose: Mapped[Optional[str]] = mapped_column(String(255))


class InterfaceGroupOpenPort(TimestampMixin, Base):
    """Открытый порт/протокол, который группа портов (manage_open_ports) записывает в каждый свой
    порт. Как и OpenPort, port/protocol берутся только из справочника «Протоколы и порты» по
    protocol_catalog_id. Отдельная таблица с настоящим FK, а не полиморфный OpenPort: у группы нет
    owner_type/owner_id, и защита от «висячих» ссылок (services/integrity.py) не требуется."""

    __tablename__ = "interface_group_open_ports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("interface_groups.id", ondelete="CASCADE"), index=True)
    # Без каскада: протокол, занятый портом группы, удалить нельзя.
    protocol_catalog_id: Mapped[str] = mapped_column(ForeignKey("protocol_port_catalogs.id"), index=True)
    transport_protocol: Mapped[str] = mapped_column(String(10), default="TCP", server_default="TCP")
    description: Mapped[Optional[str]] = mapped_column(Text)


class InterfaceGroupSubinterface(TimestampMixin, Base):
    """Подинтерфейс группы портов (manage_subinterfaces): шаблон, который группа записывает в каждый свой порт как
    models.DeviceSubinterface с именем `<порт>.<номер VLAN>` (значения материализуются в порты, как и остальные параметры
    группы, — отчёты и схемы читают итоговые подинтерфейсы портов и о группах ничего не знают).

    Строки порта и шаблона сопоставляются по VLAN: на порту один VLAN используется один раз, поэтому и в группе VLAN
    уникален. VLAN обязан входить в VLAN группы (режим порта и VLAN задаёт сама группа) — это проверяет
    services/crud/interface_group_subinterfaces.py. vlan_id без каскада: VLAN, на котором есть подинтерфейс группы, удалить
    нельзя. group_id — ON DELETE CASCADE: шаблон принадлежит группе (вместе со своими IP и открытыми портами ниже).

    IP-адреса и открытые порты шаблона — отдельные таблицы с настоящим FK (как у interface_group_open_ports), а не
    полиморфные ip_addresses/open_ports: шаблон не должен попадать в общие списки IP и открытых портов реестра."""

    __tablename__ = "interface_group_subinterfaces"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    group_id: Mapped[str] = mapped_column(ForeignKey("interface_groups.id", ondelete="CASCADE"), index=True)
    vlan_id: Mapped[str] = mapped_column(ForeignKey("vlans.id"), index=True)
    is_management: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_data_transfer: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)


class InterfaceGroupSubinterfaceIP(TimestampMixin, Base):
    """IP-адрес подинтерфейса группы портов (см. InterfaceGroupSubinterface): записывается в IP каждого подинтерфейса порта."""

    __tablename__ = "interface_group_subinterface_ips"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    subinterface_id: Mapped[str] = mapped_column(ForeignKey("interface_group_subinterfaces.id", ondelete="CASCADE"), index=True)
    ip_address: Mapped[str] = mapped_column(String(64))
    prefix_length: Mapped[Optional[int]] = mapped_column(Integer)
    purpose: Mapped[Optional[str]] = mapped_column(String(255))


class InterfaceGroupSubinterfaceOpenPort(TimestampMixin, Base):
    """Открытый порт/протокол подинтерфейса группы портов (см. InterfaceGroupSubinterface); port/protocol — только из справочника."""

    __tablename__ = "interface_group_subinterface_open_ports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    subinterface_id: Mapped[str] = mapped_column(ForeignKey("interface_group_subinterfaces.id", ondelete="CASCADE"), index=True)
    # Без каскада: протокол, занятый портом группы, удалить нельзя.
    protocol_catalog_id: Mapped[str] = mapped_column(ForeignKey("protocol_port_catalogs.id"), index=True)
    transport_protocol: Mapped[str] = mapped_column(String(10), default="TCP", server_default="TCP")
    description: Mapped[Optional[str]] = mapped_column(Text)


class InterfaceType(TimestampMixin, Base):
    __tablename__ = "interface_types"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)


class InterfaceSpeed(TimestampMixin, Base):
    __tablename__ = "interface_speeds"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[Optional[str]] = mapped_column(Text)


class OpenPort(TimestampMixin, Base):
    """Открытый порт/протокол владельца (ВМ или интерфейс физ. устройства, см. owner_type/owner_id).

    port/protocol НЕ принимаются от клиента напрямую (правка "убрать текстовые поля Порт/Протокол,
    эта информация уже есть в справочнике портов") — единственный вход для них — protocol_catalog_id.
    port/protocol больше не отдельные колонки (правка "справочник — единственный источник правды
    для порта/протокола", см. миграцию b7f2c1e5a904_isprotocol_catalog_required): значения ВСЕГДА
    читаются join'ом к protocol_port_catalogs по protocol_catalog_id при каждом чтении (см.
    services/serialization.py:enrich_open_port(s), reporting/labels.py:open_port_label) — правка записи
    справочника сразу отражается на уже созданных портах, без их отдельного пересохранения (то,
    чего не было до этой правки — старая версия хранила снимок port/protocol на самой записи и
    актуализировала его только при пересохранении именно этой записи порта). protocol_catalog_id
    обязателен (NOT NULL, миграция a1b7c9d3e502)."""

    __tablename__ = "open_ports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    owner_type: Mapped[str] = mapped_column(String(50))
    owner_id: Mapped[str] = mapped_column(String(36))
    transport_protocol: Mapped[str] = mapped_column(String(10), default="TCP", server_default="TCP")
    protocol_catalog_id: Mapped[str] = mapped_column(ForeignKey("protocol_port_catalogs.id"), index=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64))
    description: Mapped[Optional[str]] = mapped_column(Text)
