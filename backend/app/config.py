from __future__ import annotations
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable

from .constants import AUDIT_RETENTION_MAX_DAYS, BACKUP_DEFAULT_INTERVAL_HOURS, BACKUP_DEFAULT_KEEP, REPORT_MAX_CONCURRENT_LIMIT

# Переменные окружения как отображение: настройки читаются из os.environ, а тесты и вызывающий код могут передать свой словарь, не
# меняя процесс.
Environ = Mapping[str, str]


def _environ(env: Environ | None) -> Environ:
    return os.environ if env is None else env


def _number_env(
    name: str, default: Any, cast: Callable[[str], Any], *, minimum: Any = None, maximum: Any = None, env: Environ | None = None
) -> Any:
    """Число из переменной окружения: не задана, пуста или из одних пробелов — ``default``; нечисловое значение или меньше ``minimum`` —
    явная ошибка запуска с ИМЕНЕМ переменной (а не молчаливое игнорирование опечатки и не безымянный ``invalid literal for int()``).

    Пустая строка — обычное дело: так выглядят незаполненные строки в ``.env`` (``VAR=``), а docker-compose передаёт в контейнер пустое
    значение вместо отсутствующего; «голый» ``int(os.getenv(...))`` на такой строке уронил бы запуск при импорте модуля.
    ``inf`` и ``nan`` у дробных значений — тоже ошибка запуска. ``minimum=None`` / ``maximum=None`` — нижней / верхней границы нет.
    ``env`` — откуда читать (по умолчанию ``os.environ``)."""
    raw = _environ(env).get(name, "").strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError as exc:
        raise ValueError(f"{name}: ожидается число, получено {raw!r}") from exc
    # float('inf') проходит проверку минимума, а nan — любую; ошибка вылезла бы позже, в рантайме
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{name}: ожидается конечное число, получено {raw!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name}: значение не может быть меньше {minimum} ({raw})")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name}: значение не может быть больше {maximum} ({raw})")
    return value


def _optional_number_env(name: str, cast: Callable[[str], Any], *, env: Environ | None = None) -> Any:
    """Необязательное неотрицательное число: не задано или пусто — None (остаётся значение SQLAlchemy по умолчанию), отрицательное или
    нечисловое — ошибка запуска. Частный случай ``_number_env``."""
    return _number_env(name, None, cast, minimum=0, env=env)


def _csv_env(name: str, default: str = "", *, env: Environ | None = None) -> list[str]:
    """Список из переменной окружения через запятую: пробелы и пустые элементы отбрасываются."""
    return [item.strip() for item in _environ(env).get(name, default).split(",") if item.strip()]


_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


def _flag_env(name: str, *, env: Environ | None = None) -> bool:
    """Булев переключатель из переменной окружения: «1», «true», «yes», «on» (регистр и пробелы не важны) — включено, всё
    остальное и пусто — выключено. Для настроек, где «выключено» — безопасное значение; для переключателей безопасности с включённым
    умолчанием — ``_bool_env``."""
    return _environ(env).get(name, "").strip().lower() in _TRUE


def _bool_env(name: str, default: bool, *, env: Environ | None = None) -> bool:
    """Строгий булев переключатель: не задан или пуст — ``default``; «1/true/yes/on» — True; «0/false/no/off» — False (регистр и
    пробелы не важны). Любое другое значение — ошибка запуска: опечатка в настройке безопасности не должна молча оставлять умолчание."""
    raw = _environ(env).get(name, "").strip().lower()
    if not raw:
        return default
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise ValueError(f"{name}: допустимы 1/0, true/false, yes/no, on/off, получено {raw!r}")


def _tristate_env(name: str, *, env: Environ | None = None) -> bool | None:
    """Переключатель «авто / да / нет»: не задано, пусто или «auto» — None (решает программа), остальное — как у ``_bool_env``."""
    raw = _environ(env).get(name, "").strip().lower()
    if raw in {"", "auto"}:
        return None
    if raw in _TRUE | _FALSE:
        return raw in _TRUE
    raise ValueError(f"{name}: допустимы auto, 1 или 0, получено {raw!r}")


def _int_env(name: str, default: int, *, minimum: int | None = None, maximum: int | None = None, env: Environ | None = None) -> int:
    """Целое из переменной окружения (правила — у ``_number_env``), но с типом ``int`` для проверки типов настроек."""
    return int(_number_env(name, default, int, minimum=minimum, maximum=maximum, env=env))


def _float_env(
    name: str, default: float, *, minimum: float | None = None, maximum: float | None = None, env: Environ | None = None
) -> float:
    """Дробное из переменной окружения (правила — у ``_number_env``), но с типом ``float``."""
    return float(_number_env(name, default, float, minimum=minimum, maximum=maximum, env=env))


def _optional_int_env(name: str, *, env: Environ | None = None) -> int | None:
    """Необязательное неотрицательное целое: не задано или пусто — None (см. ``_optional_number_env``)."""
    value = _optional_number_env(name, int, env=env)
    return None if value is None else int(value)


def _optional_float_env(name: str, *, env: Environ | None = None) -> float | None:
    """Необязательное неотрицательное дробное: не задано или пусто — None (см. ``_optional_number_env``)."""
    value = _optional_number_env(name, float, env=env)
    return None if value is None else float(value)


BASE_DIR = Path(__file__).resolve().parents[2]


# Параметр плановых копий → переменная окружения, которой он задаётся (пустая переменная считается не заданной).
BACKUP_PARAMETER_VARIABLES = {
    "interval_hours": "INFRA_REGISTRY_BACKUP_INTERVAL_HOURS",
    "keep": "INFRA_REGISTRY_BACKUP_KEEP",
    "directory": "INFRA_REGISTRY_BACKUP_DIR",
}


def _backup_dir(data_dir: Path, *, env: Environ | None = None) -> Path:
    """Каталог плановых копий: ``INFRA_REGISTRY_BACKUP_DIR`` (абсолютный путь; пусто — по умолчанию) или ``<каталог данных>/backups``.

    По умолчанию — внутри каталога данных: в Docker он лежит в томе и переживает пересоздание контейнера. Копия на том же диске, что и база,
    от поломки диска не спасает — для этого каталог задают на другом диске или сетевом ресурсе. Относительный путь не принимается: от
    какого каталога его считать, у EXE, службы и контейнера разное, и копии оказались бы там, где их не ищут."""
    raw = _environ(env).get("INFRA_REGISTRY_BACKUP_DIR", "").strip()
    if not raw:
        return data_dir / "backups"
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError(f"INFRA_REGISTRY_BACKUP_DIR: нужен абсолютный путь, получено {raw!r}")
    return path


def _database_url(data_dir: Path, *, env: Environ | None = None) -> str:
    """Адрес базы данных.

    1. DATABASE_URL — готовая строка (внешний сервер, нестандартные параметры). Пароль в ней нужно экранировать самому:
       символ «@», «%xx» и подобные в нём ломают разбор адреса.
    2. Иначе, если задан INFRA_REGISTRY_DB_HOST, адрес PostgreSQL собирается из частей: INFRA_REGISTRY_DB_PORT (5432),
       POSTGRES_USER (infra), POSTGRES_PASSWORD, POSTGRES_DB (infra_registry). Так работает docker-compose.yml: пароль
       берётся из .env как есть, любые символы допустимы, экранирование делает SQLAlchemy.
    3. Иначе — файл SQLite в каталоге данных ``data_dir``: параметр обязательный, а не «по умолчанию APP_DATA_DIR» — тот объявлен ниже по
       файлу, и функция зависела бы от порядка определений в модуле."""
    variables = _environ(env)
    explicit = variables.get("DATABASE_URL", "").strip()
    if explicit:
        return explicit
    host = variables.get("INFRA_REGISTRY_DB_HOST", "").strip()
    if host:
        from sqlalchemy.engine import URL

        return URL.create(
            "postgresql+psycopg",
            username=variables.get("POSTGRES_USER", "infra") or "infra",
            password=variables.get("POSTGRES_PASSWORD") or None,
            host=host,
            port=_int_env("INFRA_REGISTRY_DB_PORT", 5432, minimum=1, maximum=65535, env=variables),
            database=variables.get("POSTGRES_DB", "infra_registry") or "infra_registry",
        ).render_as_string(hide_password=False)
    return f"sqlite:///{data_dir / 'infra_registry.db'}"


# Content-Security-Policy для интерфейса и API по умолчанию (переопределяется INFRA_REGISTRY_CSP). `'unsafe-inline'` нет нигде, в том
# числе в style-src: Vue и Vue Flow ставят стили через CSSOM (его CSP не блокирует), SVG-иконки очищаются от `style` и <style>
# (frontend-vue/src/utils/sanitizeSvg.ts), а e2e в настоящем Chromium под этой политикой валит тест при любом нарушении.
_DEFAULT_CSP_POLICY = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; font-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)


@dataclass(frozen=True, slots=True)
class Settings:
    """Настройки приложения из переменных окружения: неизменяемый снимок, собираемый одним местом (``from_env``).

    Разбор окружения ничего не создаёт на диске: каталоги создаёт ``ensure_data_dirs()`` — при старте приложения (lifespan), в launcher.py и
    в alembic/env.py. Единственный источник настроек — ``config.settings``: модули читают ``config.settings.<поле>`` в момент вызова
    (``from .. import config``), а тесты подменяют объект целиком фикстурой ``override_settings(<поле>=значение)``. Менять настройки
    в рантайме нельзя и не нужно; для тестов ``Settings.from_env({...})`` собирает объект из своего словаря, не трогая ``os.environ``.
    Модульных псевдонимов полей (``REPORT_DIR = settings.report_dir`` и т. п.) нет: их держали два источника правды, и подмена одного
    не видна тем, кто читал другой (см. tests/test_config_single_source.py)."""

    data_dir: Path
    report_dir: Path
    # Сколько дней хранятся сгенерированные отчёты: файл нужен только пока его скачивают, а каталог без очистки рос бы бесконечно. 0 —
    # не удалять никогда.
    report_retention_days: int
    # Срок хранения записей журнала аудита, дней: записи старше удаляются (services/audit_retention.py). 0 — не удалять никогда (по
    # умолчанию: журнал аудита нельзя терять молча, решение о ротации принимает владелец). Это значение по умолчанию: администратор
    # может задать срок в форме «Настройки аудита» — значение из формы (audit_settings.retention_days) важнее переменной окружения.
    audit_retention_days: int
    backup_interval_hours: float
    backup_keep: int
    backup_dir: Path
    database_url: str
    # Сколько файлов отчётов остаётся в каталоге: отчёт может сформировать любой клиент (роль viewer или вход выключен), и без квоты
    # цикл запросов заполнил бы диск; срок хранения (report_retention_days) этому не мешает. Лишние удаляются, самые старые первыми,
    # независимо от возраста. 0 — без ограничения по количеству; нечисловое значение — ошибка запуска.
    report_max_files: int
    # Сколько отчётов формируется одновременно (services/report_limits.report_slot): отчёт строится из реестра в памяти и занимает секунды
    # процессора, а лишний запрос сразу получает 503 с Retry-After, а не занимает общий пул потоков. От 1 до REPORT_MAX_CONCURRENT_LIMIT:
    # верхняя граница не даёт опечатке снять защиту; нечисловое значение или выход за границы — ошибка запуска.
    report_max_concurrent: int
    # Размер пула соединений для серверных СУБД (PostgreSQL): по умолчанию SQLAlchemy берёт 5 + 10 переполнения и ждёт соединение 30
    # с. Каждый API-запрос держит соединение обработчика; при нескольких одновременных пользователях значения можно поднять (не больше
    # max_connections сервера БД). Для SQLite не применяется.
    db_pool_options: Mapping[str, Any]
    # Основной UI — собранный Vue-фронтенд (frontend-vue/dist), см. frontend-vue/README.md. Каталог появляется только после `npm run
    # build` в frontend-vue — локально при разработке из исходников (без сборки) GET '/' отдаст понятную 500-ошибку с указанием
    # отсутствующего файла (см. spa.py:spa_fallback), а не тихо упадёт. В Docker/PyInstaller-сборке каталог собирается/копируется как
    # часть сборки (см. backend/Dockerfile, infra_registry.spec).
    frontend_dir: Path
    # CORS выключен по умолчанию (пустой список: ни одного чужого origin не разрешено): интерфейс отдаётся с того же origin, а сессия
    # живёт в cookie SameSite=Strict (скриптам — заголовок Authorization), которую чужой origin не получит. Значение '*' позволило бы
    # любой веб-странице в браузере владельца читать и менять данные локального приложения. Конкретные origin'ы нужны только
    # отдельному фронтенду, например dev-серверу Vite: INFRA_REGISTRY_CORS_ORIGINS=http://localhost:5173
    cors_allowed_origins: tuple[str, ...]
    # Прокси, которым доверяет uvicorn (его собственная переменная, значение читаем так же). Здесь нужна только для проверки
    # происхождения запросов (services/csrf_guard.py): X-Forwarded-Host учитывается лишь за настоящим прокси.
    forwarded_allow_ips: tuple[str, ...]
    # Допустимые значения заголовка Host (защита от DNS-rebinding: страница чужого домена, перенацеленная на 127.0.0.1, приходит с
    # чужим Host). По умолчанию — только локальные имена, что верно для EXE-режима (слушает 127.0.0.1) и разработки. Для серверного
    # развёртывания добавьте реальное имя хоста, например INFRA_REGISTRY_ALLOWED_HOSTS=reestr.corp.local; '*' отключает проверку
    # целиком (при выключенной аутентификации это открывает реестр чужим веб-страницам через DNS-rebinding, при старте пишется
    # предупреждение).
    allowed_hosts: tuple[str, ...]
    # Принимать заголовок Host в виде IP-адреса (http://10.0.0.5:8000) независимо от списка allowed_hosts. При DNS-rebinding в Host
    # всегда стоит имя домена злоумышленника — IP-адрес подменить через DNS нельзя, поэтому такой доступ безопасен и не требует
    # перечислять адрес сервера в настройках. Включено в docker-compose.yml (там сервер открывают по адресу компьютера); вне compose
    # по умолчанию выключено: запуск из исходников и EXE слушают только 127.0.0.1, а при клиентах из сети IP-адрес принимается и без
    # этого флага (см. main.install_http_security).
    accept_ip_hosts: bool
    # Адреса и подсети клиентов, которым разрешено подключаться (через запятую: 192.168.1.15,10.0.5.0/24). Пусто — фильтра нет и
    # пускаются все (Docker, запуск из исходников: доступ там ограничивает сетевая настройка). EXE-лаунчер всегда задаёт список из
    # файла настроек рядом с EXE (infra_registry.toml), где по умолчанию разрешена только петля 127.0.0.0/8, то есть доступ только с
    # того же компьютера.
    allowed_clients: tuple[str, ...]
    # Наибольший размер тела запроса, байт (services/body_limit.py): больше — 413 REQUEST_BODY_TOO_LARGE, тело не разбирается. Все
    # тела приложения — JSON; самый тяжёлый легитимный запрос — SVG-иконка (длиннее 256 К символов её всё равно пропускает экспорт
    # диаграммы, а в JSON с экранированием это до 1,5 МБ) — укладывается с запасом. Если реальный сценарий не проходит, поднимите
    # предел; 0 — проверка выключена (тогда защиту должен давать обратный прокси).
    max_request_body_bytes: int
    # Токен первичной настройки аутентификации. Пока аутентификация выключена (это значение по умолчанию), создавать пользователей и
    # включать её можно только с localhost без прокси-заголовков либо — если токен задан — с заголовком X-Setup-Token. Задайте токен,
    # когда приложение стоит за обратным прокси или в Docker, где адрес клиента не localhost. Слабый токен (см. weak_setup_token ниже)
    # не принимается: он приравнен к незаданному, то есть остаётся только прямой localhost.
    setup_token: str
    # Content-Security-Policy для интерфейса и API. Пустая строка отключает заголовок целиком (например, если политику выставляет
    # обратный прокси); любое другое значение заменяет политику по умолчанию.
    csp_policy: str
    # Считать ли соединение защищённым (TLS) для флага Secure у cookie сессии и заголовка HSTS. None («auto», по умолчанию) — по схеме
    # запроса из ASGI scope: «https» защищённое. Схема верна не всегда: если TLS завершает прокси, не перечисленный в FORWARDED_ALLOW_IPS,
    # uvicorn не доверяет его X-Forwarded-Proto, схема остаётся «http», и cookie уходит без Secure, а HSTS нет. True («1») —
    # всегда защищённое (за TLS-прокси; по прямому HTTP браузер не примет Secure-cookie, и вход не заработает), False («0») — никогда.
    cookie_secure: bool | None
    # Аутентификация выключаема на уровне данных (AuthSettings.enabled, см. services/auth/settings.py) — переменные ниже настраивают
    # её поведение, когда она включена, а не сам факт включения.
    auth_session_ttl_hours: float
    # 10, а не 5: от перебора с одного адреса защищает троттлинг входа (services/login_throttle.py), а блокировка учётной записи —
    # запасной рубеж против распределённого подбора; чем она чувствительнее, тем проще посторонним держать администратора
    # заблокированным. minimum=1 у порога и длины пароля: 0 блокировал бы вход после первой же ошибки / снимал бы требование к длине
    # пароля (остаются проверки «буквы и цифры»).
    auth_max_failed_attempts: int
    auth_lockout_minutes: float
    auth_min_password_length: int
    # Одновременных проверок пароля с одного адреса (общий предел на процесс — четыре, services/auth/passwords.py): без квоты
    # один клиент занимал бы все слоты, и остальные получали бы 503. За общим прокси или NAT поднимите; 0 — отключить.
    auth_hash_client_quota: int
    # Блокировка учётной записи после серии неудачных входов (выше) сама становится оружием: любой, кто достаёт до /login, может
    # держать администратора заблокированным, посылая неверные пароли (имена пользователей перечисляются — 423 подтверждает
    # существование). Поэтому блокировка отклоняет вход только с «незнакомых» адресов: адрес, с которого этот пользователь уже входил
    # успешно за последние auth_known_client_days дней, проходит проверку пароля, а подбор с него ограничивают счётчик и троттлинг
    # входа. За обратным прокси задайте forwarded_allow_ips: иначе у всех клиентов адрес прокси, и «знакомым» окажется любой. 0 —
    # отключить.
    auth_lockout_known_client_bypass: bool
    auth_known_client_days: int
    # Интерактивная документация API (/docs, /redoc, /openapi.json) по умолчанию выключена: она раскрывает полную карту API и моделей
    # данных любому посетителю (проверка входа касается только /api/*), а Swagger UI/ReDoc подгружают скрипты с внешнего CDN — в
    # закрытом контуре страницы всё равно не работают. Для разработки: INFRA_REGISTRY_ENABLE_DOCS=1 (страницы открыты без входа).
    enable_docs: bool
    # Какие параметры плановых копий заданы окружением (или toml EXE): имена из BACKUP_PARAMETER_VARIABLES. Эти значения администратор в
    # «Настройки → Резервные копии» не меняет — окружение приоритетнее (services/backup_settings.py).
    backup_from_env: frozenset[str] = frozenset()

    @classmethod
    def from_env(cls, env: Environ | None = None) -> Settings:
        """Собирает настройки из ``env`` (по умолчанию ``os.environ``). Неверное значение — ``ValueError`` с именем переменной."""
        variables = _environ(env)
        data_dir = Path(variables.get("INFRA_REGISTRY_DATA_DIR", str(BASE_DIR))).expanduser().resolve()
        report_max_files = _optional_int_env("INFRA_REGISTRY_REPORT_MAX_FILES", env=variables)
        pool_options = {
            key: value
            for key, value in {
                "pool_size": _optional_int_env("INFRA_REGISTRY_DB_POOL_SIZE", env=variables),
                "max_overflow": _optional_int_env("INFRA_REGISTRY_DB_MAX_OVERFLOW", env=variables),
                "pool_timeout": _optional_float_env("INFRA_REGISTRY_DB_POOL_TIMEOUT", env=variables),
            }.items()
            if value is not None
        }
        return cls(
            data_dir=data_dir,
            report_dir=data_dir / "reports",
            # minimum намеренно не задан: 0 и меньше — не удалять (report_cleanup.py)
            report_retention_days=_int_env("INFRA_REGISTRY_REPORT_RETENTION_DAYS", 30, env=variables),
            audit_retention_days=_int_env(
                "INFRA_REGISTRY_AUDIT_RETENTION_DAYS", 0, minimum=0, maximum=AUDIT_RETENTION_MAX_DAYS, env=variables
            ),
            # Плановые копии SQLite (services/backup_scheduler.py): интервал 0 — выключено, допустимы дробные значения (для тестов).
            backup_interval_hours=_float_env(
                "INFRA_REGISTRY_BACKUP_INTERVAL_HOURS", BACKUP_DEFAULT_INTERVAL_HOURS, minimum=0, env=variables
            ),
            backup_keep=_int_env("INFRA_REGISTRY_BACKUP_KEEP", BACKUP_DEFAULT_KEEP, minimum=1, env=variables),
            backup_dir=_backup_dir(data_dir, env=variables),
            database_url=_database_url(data_dir, env=variables),
            report_max_files=200 if report_max_files is None else report_max_files,
            report_max_concurrent=_int_env(
                "INFRA_REGISTRY_REPORT_MAX_CONCURRENT", 2, minimum=1, maximum=REPORT_MAX_CONCURRENT_LIMIT, env=variables
            ),
            db_pool_options=MappingProxyType(pool_options),
            frontend_dir=Path(variables.get("INFRA_REGISTRY_FRONTEND_DIR", str(BASE_DIR / "frontend-vue" / "dist"))).expanduser().resolve(),
            cors_allowed_origins=tuple(_csv_env("INFRA_REGISTRY_CORS_ORIGINS", env=variables)),
            forwarded_allow_ips=tuple(_csv_env("FORWARDED_ALLOW_IPS", env=variables)),
            allowed_hosts=tuple(_csv_env("INFRA_REGISTRY_ALLOWED_HOSTS", "localhost,127.0.0.1", env=variables)),
            accept_ip_hosts=_flag_env("INFRA_REGISTRY_ACCEPT_IP_HOSTS", env=variables),
            allowed_clients=tuple(_csv_env("INFRA_REGISTRY_ALLOWED_CLIENTS", env=variables)),
            max_request_body_bytes=_int_env("INFRA_REGISTRY_MAX_REQUEST_BODY_BYTES", 2 * 1024 * 1024, minimum=0, env=variables),
            setup_token=variables.get("INFRA_REGISTRY_SETUP_TOKEN", ""),
            csp_policy=variables.get("INFRA_REGISTRY_CSP", _DEFAULT_CSP_POLICY),
            cookie_secure=_tristate_env("INFRA_REGISTRY_COOKIE_SECURE", env=variables),
            # минимум — одна минута: меньшее значение (в т. ч. 0) делает сессию непригодной: вход проходит, а следующий запрос — 401
            auth_session_ttl_hours=_float_env("INFRA_REGISTRY_SESSION_TTL_HOURS", 12.0, minimum=1 / 60, env=variables),
            auth_max_failed_attempts=_int_env("INFRA_REGISTRY_AUTH_MAX_ATTEMPTS", 10, minimum=1, env=variables),
            auth_lockout_minutes=_float_env("INFRA_REGISTRY_AUTH_LOCKOUT_MINUTES", 15.0, minimum=0, env=variables),
            auth_min_password_length=_int_env("INFRA_REGISTRY_AUTH_MIN_PASSWORD_LENGTH", 8, minimum=1, env=variables),
            auth_hash_client_quota=_int_env("INFRA_REGISTRY_AUTH_HASH_CLIENT_QUOTA", 2, minimum=0, env=variables),
            auth_lockout_known_client_bypass=_bool_env("INFRA_REGISTRY_AUTH_LOCKOUT_KNOWN_CLIENT_BYPASS", True, env=variables),
            auth_known_client_days=_int_env("INFRA_REGISTRY_AUTH_KNOWN_CLIENT_DAYS", 30, minimum=0, env=variables),
            enable_docs=_flag_env("INFRA_REGISTRY_ENABLE_DOCS", env=variables),
            backup_from_env=frozenset(name for name, variable in BACKUP_PARAMETER_VARIABLES.items() if variables.get(variable, "").strip()),
        )


# Единственный разбор окружения при импорте модуля. Каталоги здесь НЕ создаются: иначе любой скрипт или тест, импортировавший
# app.config, оставлял бы папки в текущем каталоге; их создаёт ensure_data_dirs().
settings = Settings.from_env()


def ensure_data_dirs(*directories: Path) -> None:
    """Создаёт каталоги данных (без аргументов — data_dir и report_dir настроек); существующие не трогает.

    Вызывается явно: из lifespan приложения, launcher.py (EXE) и alembic/env.py (миграции из командной строки и из docker-entrypoint.sh,
    где SQLite-файл лежит в каталоге данных). Значения по умолчанию читаются при вызове, а не при импорте: тесты подменяют
    ``config.settings.report_dir``. Нельзя создать каталог (нет прав, диск только для чтения) — ``OSError`` с путём в тексте, а не
    молчаливое продолжение."""
    for directory in directories or (settings.data_dir, settings.report_dir):
        directory.mkdir(parents=True, exist_ok=True)


# Подкаталог REPORT_DIR для отчётов журнала аудита: в них логины, адреса и неудачные входы, поэтому их скачивает только
# администратор, а общий эндпоинт скачивания ищет файлы лишь в корне REPORT_DIR и до этого подкаталога не дотянется. Создаётся при
# первом отчёте.
AUDIT_REPORT_SUBDIR = "audit"


APP_VERSION = "2.169.0"


# Значения-заглушки из .env.example и самые ходовые слабые пароли. docker-compose.yml требует лишь непустое значение, поэтому
# скопированный и не отредактированный .env запускался без возражений, а публичная заглушка вместо токена давала бы право с любого адреса
# создать администратора и включить аутентификацию. Запуск не блокируется (существующие установки продолжают
# работать): при старте в журнал пишется предупреждение (startup_checks.warn_if_weak_secrets), а слабый токен установки сервер не принимает
# (services/auth/guards.require_setup_access). Пароль БД только предупреждается.
PLACEHOLDER_SECRETS = frozenset({"change_me", "change_me_long_random_string", "changeme", "password", "secret"})
# Токен из `openssl rand -hex 24` — 48 символов; 16 — нижняя граница, ниже которой перебор по сети уже реалистичен.
MIN_SETUP_TOKEN_LENGTH = 16
# Пароль БД только предупреждается как заведомо слабый: порт БД в compose наружу не публикуется, поэтому планка ниже.
MIN_DB_PASSWORD_LENGTH = 8


def weak_secret(value: str, min_length: int) -> bool:
    """Секрет задан, но это заглушка из .env.example (без учёта регистра и пробелов по краям) или он короче ``min_length``.
    Пустое значение слабым не считается: «не задан» — другой случай, его обрабатывает вызывающий код (токен выключен и т. п.)."""
    return bool(value) and (value.strip().lower() in PLACEHOLDER_SECRETS or len(value) < min_length)


def weak_setup_token(token: str) -> bool:
    """Токен первичной настройки (INFRA_REGISTRY_SETUP_TOKEN) — заглушка или короче MIN_SETUP_TOKEN_LENGTH."""
    return weak_secret(token, MIN_SETUP_TOKEN_LENGTH)


def weak_db_password(password: str) -> bool:
    """Пароль БД (POSTGRES_PASSWORD или пароль из DATABASE_URL) — заглушка или короче MIN_DB_PASSWORD_LENGTH."""
    return weak_secret(password, MIN_DB_PASSWORD_LENGTH)
