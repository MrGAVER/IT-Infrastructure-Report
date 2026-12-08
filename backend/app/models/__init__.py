"""Модели БД (SQLAlchemy): пакет по предметным областям; всё, что было в одном файле, по-прежнему импортируется отсюда.

Раньше это был один файл на 1150 строк и семьдесят моделей: навигация и разбор диффов были
затруднены. Модели не ссылаются друг на друга классами (связи — внешние ключи-строки, relationship() нет), поэтому разбиение чисто
механическое: публичные импорты `from app.models import X` не изменились. Каждый модуль подключён здесь — это обязательно: так все
таблицы попадают в `Base.metadata` (alembic, `create_all`, тест соответствия миграций моделям).

Где что лежит:
* `base` — основа моделей: декларативная база и миксин с временными метками.
* `locations` — расположение оборудования: структурные единицы, здания, помещения, стойки.
* `information_systems` — информационные системы и их справочники: подразделения, протоколы, источники,
  организации поддержки, СКЗИ, размещение.
* `devices` — физические устройства и справочники, на которые они ссылаются: категории, типы, производители, модели, встроенные ОС, стеки.
* `interfaces` — порты устройств и всё, что на них висит: подинтерфейсы, группы портов, типы и скорости, открытые порты.
* `network` — сетевая логика: IP-адреса, VLAN и домены VLAN, подключения между портами, правила согласования портов.
* `workloads` — нагрузка на устройствах: операционные системы, виртуальные машины, контейнеры, программные активы и их установки.
* `report_templates` — шаблоны конструктора отчётов и их версии.
* `diagrams` — схемы сети: иконки, сохранённые схемы, раскладка и состояние групп.
* `auth` — аутентификация: пользователи, сессии, настройки включения.
* `audit` — журнал аудита, его настройки и одобрения проблем проверки данных.
* `system` — служебные таблицы приложения: пользовательские настройки и отметки о посеве справочников.
"""

from __future__ import annotations

from .base import (
    Base,
    TimestampMixin,
)
from .locations import (
    Building,
    Rack,
    Room,
    StructuralUnit,
)
from .information_systems import (
    CryptoProtectionMeans,
    Department,
    InformationSystem,
    InformationSystemSource,
    ISDepartment,
    ISPlacementAsset,
    ISProtocol,
    PlacementAsset,
    ProtocolPortCatalog,
    SupportMethod,
    SupportOrganization,
)
from .devices import (
    DeviceCategory,
    DeviceModel,
    DeviceStack,
    DeviceStackMember,
    DeviceStackVLAN,
    DeviceType,
    EmbeddedOperatingSystem,
    Manufacturer,
    PhysicalDevice,
)
from .interfaces import (
    DeviceInterface,
    DeviceSubinterface,
    InterfaceGroup,
    InterfaceGroupIP,
    InterfaceGroupOpenPort,
    InterfaceGroupSubinterface,
    InterfaceGroupSubinterfaceIP,
    InterfaceGroupSubinterfaceOpenPort,
    InterfaceGroupVLAN,
    InterfaceSpeed,
    InterfaceType,
    OpenPort,
)
from .network import (
    Connection,
    ConnectionType,
    DeviceTypeVLAN,
    InterfaceVLAN,
    IPAddress,
    PhysicalDeviceVLAN,
    PortSyncRule,
    VLAN,
    VLANDomain,
    VLANDomainDevice,
)
from .workloads import (
    Container,
    DeployedSoftware,
    OperatingSystem,
    OperatingSystemCategory,
    SoftwareAsset,
    VirtualMachine,
)
from .report_templates import (
    ReportTemplate,
    ReportTemplateVersion,
)
from .diagrams import (
    DiagramGroupState,
    DiagramIcon,
    DiagramLayout,
    SavedDiagram,
)
from .auth import (
    AuthSession,
    AuthSettings,
    normalize_username,
    User,
)
from .audit import (
    AuditLog,
    AuditSettings,
    ConsistencyApproval,
)
from .system import (
    AppPreference,
    CatalogSeedMarker,
)

__all__ = [
    "AppPreference",
    "AuditLog",
    "AuditSettings",
    "AuthSession",
    "AuthSettings",
    "Base",
    "Building",
    "CatalogSeedMarker",
    "Connection",
    "ConnectionType",
    "ConsistencyApproval",
    "Container",
    "CryptoProtectionMeans",
    "Department",
    "DeployedSoftware",
    "DeviceCategory",
    "DeviceInterface",
    "DeviceModel",
    "DeviceStack",
    "DeviceStackMember",
    "DeviceStackVLAN",
    "DeviceSubinterface",
    "DeviceType",
    "DeviceTypeVLAN",
    "DiagramGroupState",
    "DiagramIcon",
    "DiagramLayout",
    "EmbeddedOperatingSystem",
    "InformationSystem",
    "InformationSystemSource",
    "InterfaceGroup",
    "InterfaceGroupIP",
    "InterfaceGroupOpenPort",
    "InterfaceGroupSubinterface",
    "InterfaceGroupSubinterfaceIP",
    "InterfaceGroupSubinterfaceOpenPort",
    "InterfaceGroupVLAN",
    "InterfaceSpeed",
    "InterfaceType",
    "InterfaceVLAN",
    "IPAddress",
    "ISDepartment",
    "ISPlacementAsset",
    "ISProtocol",
    "Manufacturer",
    "normalize_username",
    "OpenPort",
    "OperatingSystem",
    "OperatingSystemCategory",
    "PhysicalDevice",
    "PhysicalDeviceVLAN",
    "PlacementAsset",
    "PortSyncRule",
    "ProtocolPortCatalog",
    "Rack",
    "ReportTemplate",
    "ReportTemplateVersion",
    "Room",
    "SavedDiagram",
    "SoftwareAsset",
    "StructuralUnit",
    "SupportMethod",
    "SupportOrganization",
    "TimestampMixin",
    "User",
    "VirtualMachine",
    "VLAN",
    "VLANDomain",
    "VLANDomainDevice",
]
