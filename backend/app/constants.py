"""
Именованные константы для значений, которые иначе были бы магическими строками, разбросанными по
местам использования backend/app/services/crud/. Коды ошибок и типы действий аудита пересекают
границу backend/frontend (frontend сверяется с этими же строками при разборе ответа API), поэтому
разделяемой Python/JS-константы тут нет и быть не может — но именование на каждой стороне снижает
риск опечатки на месте использования и документирует набор допустимых значений в одном месте.
"""

from __future__ import annotations


class ErrorCode:
    """Коды в detail.code структурированных ошибок API (см. parseApiError() во фронтенде)."""

    DUPLICATE_SYSTEM_NAME = "DUPLICATE_SYSTEM_NAME"
    RACK_POSITION_OCCUPIED = "RACK_POSITION_OCCUPIED"
    PORT_ALREADY_CONNECTED = "PORT_ALREADY_CONNECTED"
    CONNECTION_SAME_PORT = "CONNECTION_SAME_PORT"
    REFERENCED_BY_OTHER_RECORDS = "REFERENCED_BY_OTHER_RECORDS"
    DUPLICATE_USERNAME = "DUPLICATE_USERNAME"
    WEAK_PASSWORD = "WEAK_PASSWORD"  # nosec B105 # код ошибки API, не пароль
    LAST_ADMIN_ACCOUNT = "LAST_ADMIN_ACCOUNT"
    ACCOUNT_LOCKED = "ACCOUNT_LOCKED"
    AUTH_REQUIRES_ADMIN = "AUTH_REQUIRES_ADMIN"
    SETUP_ACCESS_DENIED = "SETUP_ACCESS_DENIED"
    CLIENT_NOT_ALLOWED = "CLIENT_NOT_ALLOWED"
    CROSS_ORIGIN_BLOCKED = "CROSS_ORIGIN_BLOCKED"
    TOO_MANY_ATTEMPTS = "TOO_MANY_ATTEMPTS"
    WRONG_CURRENT_PASSWORD = "WRONG_CURRENT_PASSWORD"  # nosec B105 # код ошибки API, не пароль
    INTEGRITY_ERROR = "INTEGRITY_ERROR"
    REQUEST_BODY_TOO_LARGE = "REQUEST_BODY_TOO_LARGE"
    # 409 на PUT /resources/{ресурс}/{id}: клиент прислал expected_updated_at,
    # а запись с тех пор изменил другой пользователь.
    STALE_RECORD = "STALE_RECORD"
    # 428 на PUT /resources/{ресурс}/{id}: версия записи (expected_updated_at) не передана.
    VERSION_REQUIRED = "VERSION_REQUIRED"


class AuditAction:
    """Значения поля action в audit_log (см. actionLabels во фронтенде для их русских подписей)."""

    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    SYNC = "SYNC"
    LOGIN = "LOGIN"
    LOGIN_FAILED = "LOGIN_FAILED"
    LOGOUT = "LOGOUT"


class UserRole:
    """Роли учётных записей (см. models.User.role). Ровно два уровня — этого достаточно для
    разделения «может смотреть реестр» / «может его менять и администрировать учётные записи»;
    более гранулярные права (per-resource) не запрашивались и добавили бы сложность без текущей
    потребности."""

    ADMIN = "admin"
    VIEWER = "viewer"
    ALL = frozenset({ADMIN, VIEWER})


class SourceType:
    """Допустимые значения InformationSystemSource.source_type."""

    MANUAL = "manual"
    DEVICE = "device"
    VM = "vm"
    CONTAINER = "container"

    ALL = frozenset({MANUAL, DEVICE, VM, CONTAINER})


class OwnerType:
    """Допустимые значения owner_type для полиморфных связей без FK на уровне БД: OpenPort,
    DeployedSoftware, IPAddress (см. их докстринги в models/) — общий набор владельцев, но не
    каждая модель использует все значения (например, у DeployedSoftware нет DEVICE_INTERFACE —
    ПО разворачивается на устройстве целиком, а не на конкретном порту)."""

    PHYSICAL_DEVICE = "physical_device"
    VIRTUAL_MACHINE = "virtual_machine"
    # п.1.4 (батч4): открытые порты физического устройства переехали с уровня устройства на
    # уровень конкретного интерфейса (порта) — см. services/crud/interfaces.py:_sync_single_interface и
    # миграцию 20260911_ports_per_interface. PHYSICAL_DEVICE оставлен как есть (не удаляем и не
    # мигрируем принудительно записи устройств с более чем одним интерфейсом — см. докстринг
    # миграции) — новые записи через новый UI создаются уже с DEVICE_INTERFACE.
    DEVICE_INTERFACE = "device_interface"
    # Подинтерфейс порта устройства (models.DeviceSubinterface): IP-адреса и открытые порты
    # подинтерфейса хранятся теми же полиморфными таблицами, что и у порта, но под отдельным
    # owner_type — так существующие потребители DEVICE_INTERFACE (отчёты, диаграммы, подключения,
    # каскад режима порта) не считают подинтерфейс физическим портом.
    DEVICE_SUBINTERFACE = "device_subinterface"
    # Только для IPAddress (миграция d8e35a1c7f60) — IP-адрес(а) "ручного" источника ИС
    # (InformationSystemSource.source_type == 'manual'), владелец — сама строка source, а не
    # напрямую информационная система (у одной ИС может быть несколько source-строк, у каждой
    # свой независимый список IP).
    INFORMATION_SYSTEM_SOURCE = "information_system_source"


# Наибольший срок хранения журнала аудита, дней. Одна граница для переменной окружения (config.py), схемы API (schemas.py), ответа настроек
# и документации; константа лежит здесь, а не в schemas.py, чтобы ни config, ни сервисы не зависели от слоя транспорта.
AUDIT_RETENTION_MAX_DAYS = 3650

# Плановые копии SQLite (services/backup_scheduler.py): умолчания и границы значений, которые администратор задаёт в
# «Настройки → Резервные копии». Интервал 0 — копии выключены; через интерфейс — не чаще раза в час (чаще — только переменной окружения,
# для проверок): копия читает всю базу (API online-backup), а частые копии быстро вытесняют из ротации старые. Верхние границы защищают
# от опечатки в лишний ноль.
BACKUP_DEFAULT_INTERVAL_HOURS = 24.0
BACKUP_DEFAULT_KEEP = 7
BACKUP_MIN_INTERVAL_HOURS = 1.0
BACKUP_MAX_INTERVAL_HOURS = 24.0 * 366
BACKUP_MAX_KEEP = 365
# Плановая копия идёт шагами (sqlite3.Connection.backup(pages=…, sleep=…)): между шагами блокировка чтения источника снимается, и запись
# приложения не ждёт конца всей копии (одношаговый backup держал её всё время — на базе в сотни мегабайт запись ждала секундами,
# а на медленном каталоге-приёмнике — вплоть до «database is locked»). 256 страниц — около 1 МиБ при странице 4 КиБ. Если источник
# меняет другое соединение, SQLite перезапускает копирование с начала: общее время ограничено, по истечении плановая копия
# считается неудавшейся (повтор через час).
BACKUP_PAGES_PER_STEP = 256
BACKUP_STEP_SLEEP_SECONDS = 0.005
BACKUP_MAX_SECONDS = 600.0

# Верхняя граница параметра offset во всех постраничных GET: int32 с запасом хватает любому реестру. Без границы offset ≥ 2**63 доходил
# до драйвера SQLite (OverflowError: Python int too large to convert to SQLite INTEGER) и отвечал 500; на PostgreSQL такое значение
# тоже не помещается в bigint. Значение за границей — обычный 422 от валидации запроса.
MAX_PAGE_OFFSET = 2_147_483_647

# Наибольшая длина строки поиска `q` во всех списках: поиск строит LIKE по всем текстовым колонкам, и неограниченная строка
# превращается в неограниченный запрос. Одно число для журнала аудита, подключений, универсальных списков и выбора устройств.
MAX_SEARCH_LENGTH = 200

# Пределы пользовательской SVG-иконки (diagram-icons).
# Длина: свыше неё иконку пропускает экспорт диаграммы (.drawio/.vsdx), то есть она бесполезна
# и лишь раздувает каждый ответ GET /resources/diagram-icons.
# Глубина и число элементов: обычная иконка — несколько десятков узлов в 3–6 уровней; без границ принималась
# разметка в 150 000 вложенных <g>, которую потом обходят рекурсивные растеризаторы
# и санитайзер в браузере.
MAX_CUSTOM_ICON_SVG_LENGTH = 256 * 1024
MAX_SVG_DEPTH = 32
MAX_SVG_NODES = 5000
# Число <use> в одной иконке: каждый <use> рисует целевой элемент заново, поэтому без границы короткая разметка разворачивается в
# миллионы отрисованных элементов. Обычной иконке нужно несколько повторов одного символа.
MAX_SVG_USE_ELEMENTS = 32

# Наибольшее число одновременно действующих сессий одного пользователя. Сессия живёт фиксированные 12 часов без
# скользящего продления, а каждый вход создаёт новую строку: скрипт или забытая вкладка, входящая снова и снова, копил бы тысячи строк
# `auth_sessions` и раздувал список «Мои сессии». При входе сверх предела удаляются самые старые сессии этого пользователя.
MAX_SESSIONS_PER_USER = 20

# Наибольшее допустимое INFRA_REGISTRY_REPORT_MAX_CONCURRENT: параллельные отчёты делят общий пул потоков (~40), и верхняя граница не даёт
# опечатке снять защиту от занятого пула.
REPORT_MAX_CONCURRENT_LIMIT = 16
