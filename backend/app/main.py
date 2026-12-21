from __future__ import annotations
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DataError, OperationalError, ProgrammingError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from . import config
from .config import APP_VERSION, MIN_DB_PASSWORD_LENGTH, MIN_SETUP_TOKEN_LENGTH, ensure_data_dirs, weak_db_password, weak_setup_token
from .api.audit_log import router as audit_log_router
from .api.backup_settings import router as backup_settings_router
from .api.auth import router as auth_router
from .api.consistency import router as consistency_router
from .api.device_stacks import router as device_stacks_router
from .api.devices import router as devices_router
from .api.diagrams import router as diagrams_router
from .api.frontend_assets import router as frontend_assets_router
from .api.listings import router as listings_router
from .api.port_config import router as port_config_router
from .api.port_sync import router as port_sync_router
from .api.preferences import router as preferences_router
from .api.report_builder import router as report_builder_router
from .api.reports import router as reports_router
from .api.resources import router as resources_router
from .api.system import router as system_router
from .api.vlan import router as vlan_router
from .api.vms import router as vms_router
from .db import SessionLocal
from .services.auth import AuthGateMiddleware, get_or_create_auth_settings
from .services.auth.security_headers import SecurityHeadersMiddleware
from .services.backup_scheduler import BackupScheduler
from .services.body_limit import BodySizeLimitMiddleware
from .services.catalogs import seed_defaults
from .services.csrf_guard import SameOriginGuardMiddleware, forwarded_host_trusted
from .services.gzip_responses import SelectiveGZipMiddleware
from .services.integrity import ReferencedRecordError
from .services.network_access import (
    ClientAccessMiddleware,
    IpLiteralTrustedHostMiddleware,
    IPNetwork,
    has_remote_clients,
    parse_client_networks,
)
from .services.audit_retention import run_scheduled_cleanup_in_own_session, warn_if_retention_shortens_known_client_window
from .services.consistency.approvals import rekey_legacy_approvals
from .services.port_sync_store import ensure_default_rules
from .services.runtime import AppRuntime
from .services.openapi_errors import install_error_formats
from .services.request_errors import request_validation_handler

logger = logging.getLogger(__name__)

# Разобранный INFRA_REGISTRY_ALLOWED_CLIENTS. Неверная запись — ValueError при импорте: приложение не
# должно молча стартовать с «открытым» доступом из-за опечатки в адресе.
ALLOWED_CLIENT_NETWORKS: list[IPNetwork] = parse_client_networks(config.settings.allowed_clients)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_data_dirs()  # config при импорте ничего не создаёт: каталог данных и отчётов появляются здесь
    seed_catalogs_on_startup()
    rekey_approvals_on_startup()
    cleanup_audit_log_on_startup()
    scheduler = (
        BackupScheduler()
    )  # плановые копии SQLite (задачи нет, если выключены или база не SQLite); администратор перезапускает его из настроек
    app.state.backup_scheduler = scheduler
    await scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()


# Порядок add_middleware() важен: Starlette оборачивает мидлвари в порядке, ОБРАТНОМ порядку
# регистрации (последний добавленный — самый внешний). AuthGateMiddleware иногда завершает запрос
# сам, не вызывая приложение под собой (короткое замыкание на 401/403) — если бы CORSMiddleware оказался ВНУТРИ
# него, эти ответы уходили бы клиенту без CORS-заголовков, и браузер в dev-режиме (Vite на отдельном
# порту, см. CORS_ALLOWED_ORIGINS) показывал бы малопонятную CORS-ошибку вместо настоящих 401/403.
# Поэтому AuthGateMiddleware регистрируется ПЕРВЫМ (внутри), а CORS и проверка Host — ПОСЛЕ него
# (снаружи), см. install_http_security().
def install_http_security(
    app: FastAPI,
    *,
    allowed_hosts: list[str],
    cors_origins: list[str],
    allowed_clients: list[IPNetwork] | None = None,
    trust_forwarded_host: bool = False,
    max_body_bytes: int | None = None,
    accept_ip_hosts: bool = False,
) -> None:
    """CORS, проверка заголовка Host, проверка origin, предел размера тела и список разрешённых клиентов — внешний слой защиты HTTP.

    - Пустой cors_origins — CORS не включается вовсе: чужие origin'ы не получают ни заголовков
      Access-Control-*, ни ответа на preflight, то есть браузер не даст стороннему сайту читать API.
    - allowed_hosts — TrustedHostMiddleware отвечает 400 на любой Host вне списка (защита от
      DNS-rebinding); '*' в списке разрешает любой Host. Если разрешены клиенты не только с этого компьютера
      либо включён accept_ip_hosts (INFRA_REGISTRY_ACCEPT_IP_HOSTS), Host в виде IP-адреса принимается всегда
      (http://192.168.1.10:8000): подменить его через DNS нельзя, а перечислять в настройках адрес сервера
      было бы лишним шагом. Имена проверяются по списку.
    - allowed_clients — подсети, с которых принимаются подключения (403 всем остальным). Пустой или None —
      без ограничений по адресу. Фильтр — САМЫЙ внешний слой: чужой адрес не доходит ни до проверки
      Host, ни до аутентификации.
    - SameOriginGuardMiddleware (всегда, при любом режиме аутентификации) — 403 CROSS_ORIGIN_BLOCKED на POST/PUT/PATCH/
      DELETE к /api/ с чужого origin (CSRF: CORS защищает чтение, но не мешает браузеру отправить сам запрос). Origin'ы
      из cors_origins считаются доверенными; X-Forwarded-Host учитывается при trust_forwarded_host. Стоит внутри CORS
      и проверки Host, но снаружи AuthGateMiddleware: чужая страница получает отказ раньше, чем 401/обработчик.
    - BodySizeLimitMiddleware (если задан max_body_bytes) — 413 REQUEST_BODY_TOO_LARGE на тело больше предела (тело любого размера иначе
      целиком читалось бы в память). Стоит САМЫМ внутренним из слоёв этой функции: внутри CORS, чтобы 413
      дошёл до браузера на dev-сервере с понятным текстом, а не CORS-ошибкой, и внутри проверок клиента, Host и origin — чужие
      запросы отсекаются раньше. Снаружи AuthGateMiddleware: тело больше предела не читается и до проверки входа.
    allow_credentials=False: cookie сессии (SameSite=Strict) чужой origin не получает, а скриптам вне браузера хватает заголовка
    Authorization: Bearer <токен> — широкий allow_origins вместе с allow_credentials=True был бы лишним риском без пользы."""
    if max_body_bytes is not None:
        app.add_middleware(BodySizeLimitMiddleware, max_bytes=max_body_bytes)
    app.add_middleware(SameOriginGuardMiddleware, extra_origins=cors_origins, trust_forwarded_host=trust_forwarded_host)
    if cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=cors_origins, allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
    trusted_hosts = allowed_hosts or ["localhost", "127.0.0.1"]
    if accept_ip_hosts or (allowed_clients and has_remote_clients(allowed_clients)):
        app.add_middleware(IpLiteralTrustedHostMiddleware, allowed_hosts=trusted_hosts)
    else:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=trusted_hosts)
    if allowed_clients:
        app.add_middleware(ClientAccessMiddleware, networks=allowed_clients)


async def referenced_record_handler(request: Request, exc: ReferencedRecordError) -> JSONResponse:
    """Защита уровня ORM (before_delete, см. services/integrity.py) сработала в обход
    delete_resource() — отдаём тот же 409 с тем же кодом и текстом, а не 500."""
    return JSONResponse(status_code=409, content={"detail": {"code": exc.code, "message": str(exc)}})


async def data_error_handler(request: Request, exc: DataError) -> JSONResponse:
    """Значение не подошло колонке по типу или размеру (на PostgreSQL — строка длиннее VARCHAR(n), число вне диапазона и т. п.)
    и не было поймано раньше: 422 вместо 500, текст драйвера клиенту не показывается (в нём бывают имена таблиц и
    значения). Подробности — в журнале сервера. Проверка типов и длин по метаданным модели (generic CRUD) срабатывает
    раньше и называет поле; это обработчик последней линии для остальных путей записи."""
    logger.warning("DataError при %s %s: %s", request.method, request.url.path, str(exc.orig)[:300] if exc.orig else type(exc).__name__)
    return JSONResponse(status_code=422, content={"detail": "Ошибка валидации: значение не подходит по типу или размеру."})


DATABASE_BUSY_MESSAGE = "База занята, повторите запрос."
DATABASE_BUSY_RETRY_AFTER_SECONDS = "2"


def is_database_locked(exc: OperationalError) -> bool:
    """SQLite отвечает «database is locked» («database table is locked»), когда другое соединение держит запись дольше
    busy_timeout (db.SQLITE_BUSY_TIMEOUT_MS)."""
    return "locked" in str(exc.orig).lower()


async def operational_error_handler(request: Request, exc: OperationalError) -> JSONResponse:
    """Блокировка БД при параллельных записях — временная ситуация: 503 с Retry-After вместо 500, текст драйвера клиенту не
    показывается. Любая другая операционная ошибка (БД недоступна, обрыв соединения) поднимается как есть: это сбой
    сервера, а не просьба повторить."""
    if not is_database_locked(exc):
        raise exc
    logger.warning("База данных занята при %s %s: %s", request.method, request.url.path, str(exc.orig)[:200])
    return JSONResponse(
        status_code=503,
        content={"detail": DATABASE_BUSY_MESSAGE},
        headers={"Retry-After": DATABASE_BUSY_RETRY_AFTER_SECONDS},
    )


# Первая таблица, к которой обращается старт приложения (seed_defaults читает из неё маркер): если её нет, схема БД не создана.
SCHEMA_PROBE_TABLE = "catalog_seed_markers"

SCHEMA_NOT_MIGRATED_MESSAGE = (
    f"База данных не инициализирована: в ней нет таблицы {SCHEMA_PROBE_TABLE} — не применены миграции Alembic. Выполните в каталоге "
    "backend команду «alembic upgrade head» и запустите приложение снова. Docker (команда запуска образа) и EXE (launcher.py) применяют "
    "миграции сами, поэтому эта ошибка возможна только при прямом запуске «uvicorn app.main:app» на пустой или ещё не обновлённой базе."
)


def _raise_if_schema_not_migrated(session) -> None:
    """Сбой первого же запроса к БД на старте: если причина — схемы нет вовсе (пустая база без миграций), заменяет ошибку драйвера
    («no such table … [SQL: SELECT …]») понятным указанием, что делать. Любую другую причину (недоступная БД, блокировка, права)
    не маскирует — вызывающий пробрасывает исходное исключение."""
    session.rollback()  # на PostgreSQL после ошибки транзакция прервана, и inspector в ней не сработал бы
    if not sa_inspect(session.get_bind()).has_table(SCHEMA_PROBE_TABLE):
        raise RuntimeError(SCHEMA_NOT_MIGRATED_MESSAGE) from None


def cleanup_audit_log_on_startup() -> None:
    """Ленивая очистка журнала аудита по сроку хранения при старте: срок задан и прошли сутки с прошлой очистки.
    Ошибки БД не бросает — запуск сервера из-за неё не должен падать (см. services/audit_retention.run_scheduled_cleanup).
    Заодно предупреждает, если срок хранения короче окна «знакомого адреса»."""
    run_scheduled_cleanup_in_own_session()
    warn_if_retention_shortens_known_client_window()


def rekey_approvals_on_startup() -> None:
    """Переносит одобрения проверки данных на новые отпечатки (см. consistency.approvals.rekey_legacy_approvals). Идемпотентно; сбой не
    должен мешать запуску сервера — одобрения при этом просто остаются под прежними отпечатками и видны как устаревшие."""
    session = SessionLocal()
    try:
        moved = rekey_legacy_approvals(session)
        if moved:
            logger.info("Одобрений проверки данных перенесено на новые отпечатки: %d", moved)
    except Exception:  # запуск из-за переноса падать не должен
        session.rollback()
        logger.exception("Не удалось перенести одобрения проверки данных на новые отпечатки")
    finally:
        session.close()


def seed_catalogs_on_startup():
    session = SessionLocal()
    try:
        try:
            seed_defaults(session)
        except (OperationalError, ProgrammingError):
            _raise_if_schema_not_migrated(session)
            raise
        # Стандартные правила согласования портов: добавляются по устойчивому коду, существующие (в том
        # числе изменённые администратором) не перезаписываются.
        ensure_default_rules(session)
        auth_settings = get_or_create_auth_settings(session)
        _warn_if_insecure_server_config(auth_settings.enabled)
        _warn_if_remote_access_without_auth(auth_settings.enabled)
        _warn_if_host_check_disabled(auth_settings.enabled)
        _warn_if_weak_secrets()
        _warn_if_multiple_workers()
    finally:
        session.close()


def _warn_if_weak_secrets() -> None:
    """Токен первичной настройки или пароль БД — заглушка из .env.example либо слишком короткое значение.

    docker-compose.yml требует лишь непустое значение, поэтому скопированный и не отредактированный .env запускается. Слабый токен
    сервер не принимает (services/auth/guards.require_setup_access): он приравнен к незаданному, и первичная
    настройка остаётся только за прямым localhost. Запуск НЕ блокируется (существующие установки должны продолжать работать) —
    пишется предупреждение; само значение в журнал не попадает, называется лишь переменная."""
    if weak_setup_token(config.settings.setup_token):
        logger.warning(
            "INFRA_REGISTRY_SETUP_TOKEN совпадает с заглушкой из .env.example или короче %d символов, поэтому сервер его не принимает: "
            "такое значение известно всем, и с ним первичная настройка аутентификации была бы открыта любому, кто достаёт до порта. "
            "Пока токен не заменён, она доступна только прямым соединением с localhost (в Docker — недоступна). Замените токен на "
            "длинную случайную строку, например: openssl rand -hex 24",
            MIN_SETUP_TOKEN_LENGTH,
        )
    if weak_db_password(make_url(config.settings.database_url).password or ""):  # у SQLite пароля нет — пустая строка слабой не считается
        logger.warning(
            "Пароль базы данных (POSTGRES_PASSWORD или пароль в DATABASE_URL) совпадает с заглушкой из .env.example или "
            "короче %d символов. Замените его на свой пароль.",
            MIN_DB_PASSWORD_LENGTH,
        )


# Переменные окружения, которыми число воркеров задаётся без ключа командной строки: WEB_CONCURRENCY читает gunicorn и uvicorn,
# UVICORN_WORKERS — только uvicorn. Ключ `--workers N` приложение со своей стороны увидеть не может.
_WORKER_COUNT_VARIABLES = ("WEB_CONCURRENCY", "UVICORN_WORKERS")


def _warn_if_multiple_workers() -> None:
    """Задано больше одного воркера — а приложение рассчитано на один процесс.

    Троттлинг входа и токена установки, кэш флага аутентификации, кэш графа диаграмм и ревизия реестра живут в памяти процесса
    (docs/known-limitations.md). При нескольких воркерах лимиты перебора умножаются на их число, а кэш одного воркера не узнаёт об
    изменениях, сделанных через другой. Запуск не блокируется — пишется предупреждение с именем переменной."""
    for name in _WORKER_COUNT_VARIABLES:
        raw = os.environ.get(name, "").strip()
        if raw.isdecimal() and int(raw) > 1:
            logger.warning(
                "%s=%s: приложение рассчитано на один процесс. Троттлинг входа и токена установки и кэши хранятся в памяти процесса, "
                "поэтому лимиты подбора умножаются на число воркеров, а кэш одного воркера не видит записей другого. Запустите один "
                "воркер (см. docs/known-limitations.md).",
                name,
                raw,
            )
            return


def _warn_if_remote_access_without_auth(auth_enabled: bool) -> None:
    """Доступ по сети открыт (в списке клиентов есть адреса не с этого компьютера), а аутентификация
    выключена — значит любой разрешённый адрес читает и меняет весь реестр без входа. Запуск не блокируется:
    администратор сам выбрал список адресов, а включить аутентификацию можно только на самом компьютере
    (services/auth/guards.require_setup_access) — поэтому подсказываем, как это сделать."""
    if auth_enabled or not has_remote_clients(ALLOWED_CLIENT_NETWORKS):
        return
    logger.warning(
        "Доступ по сети открыт, но аутентификация выключена: любой компьютер из списка разрешённых клиентов может "
        "читать и менять реестр без входа. Включите её на этом компьютере: «Настройки → Аутентификация» (создайте "
        "администратора и включите вход)."
    )


def _warn_if_host_check_disabled(auth_enabled: bool) -> None:
    """Проверка заголовка Host выключена ('*' в INFRA_REGISTRY_ALLOWED_HOSTS), а аутентификация выключена.

    Охранник same-origin сравнивает Origin с Host: при DNS-rebinding браузер жертвы шлёт Host: evil.example и Origin: http://evil.example,
    оба заголовка совпадают и запрос проходит — страница в браузере пользователя читает и меняет весь реестр. Предупреждение зависит
    только от самой опасной настройки, а не от типа БД (в отличие от _warn_if_insecure_server_config, которая выходит на SQLite).
    Запуск НЕ блокируется: администратор мог выбрать '*' осознанно, например за прокси, который сам проверяет Host."""
    if auth_enabled or "*" not in config.settings.allowed_hosts:
        return
    logger.warning(
        "Проверка заголовка Host отключена (INFRA_REGISTRY_ALLOWED_HOSTS=*) при выключенной аутентификации: "
        "веб-страница в браузере пользователя может обратиться к реестру через DNS-rebinding. Перечислите реальные "
        "имена сервера в INFRA_REGISTRY_ALLOWED_HOSTS или включите аутентификацию."
    )


def _warn_if_insecure_server_config(auth_enabled: bool) -> None:
    """Приложение официально поддерживает серверное развёртывание (Docker + PostgreSQL, см.
    docker-compose.yml) для нескольких сотрудников, а аутентификация по умолчанию выключена —
    рассчитано на однопользовательский локальный/EXE-сценарий (см. .env.example). В серверном сценарии
    выключенная аутентификация означает, что любой, кто достаёт до порта, имеет полный доступ на
    чтение/запись реестра (первичная настройка при этом защищена, см. services/auth/guards.require_setup_access),
    а явно заданный CORS '*' разрешает это ещё и чужим веб-страницам. Запуск НЕ блокируется — только
    предупреждение в лог; сам DATABASE_URL в сообщение не попадает, чтобы не светить пароль БД в логах."""
    if not config.settings.database_url.lower().startswith("postgresql"):
        return
    problems = []
    if not auth_enabled:
        problems.append("аутентификация выключена (AuthSettings.enabled=False)")
    if tuple(config.settings.cors_allowed_origins) == ("*",):  # поле Settings — кортеж
        problems.append("CORS разрешён для любого origin (INFRA_REGISTRY_CORS_ORIGINS=*)")
    if problems:
        logger.warning(
            "Небезопасная конфигурация серверного развёртывания на PostgreSQL: %s. Эти дефолты рассчитаны на "
            "локальный однопользовательский "
            "сценарий — для сервера, доступного нескольким сотрудникам, включите аутентификацию "
            "(см. docs/features.md, раздел «Аутентификация и авторизация») и "
            "ограничьте INFRA_REGISTRY_CORS_ORIGINS конкретными адресами.",
            "; ".join(problems),
        )


# SPA-фоллбэк для клиентского роутинга Vue (vue-router в режиме createWebHistory(), см.
# frontend-vue/src/router/index.ts) — прямой переход или обновление страницы на, например,
# '/vms' должны вернуть index.html (а не 404), чтобы роутер сам открыл нужный экран на
# клиенте, ровно как 'try_files $uri /index.html' в типичном nginx-конфиге для SPA.
#
# ВАЖНО: регистрируется САМЫМ ПОСЛЕДНИМ (в create_app() — после всех include_router и mount) —
# Starlette проверяет маршруты в порядке регистрации и возвращает первое совпадение, поэтому
# любой более специфичный путь (/api/..., /assets/..., /icons.svg, /favicon.ico — все объявлены
# раньше) перехватывается им первым, а этот catch-all ловит только то, что не подошло ни одному
# из них. /api/* исключён явно: иначе опечатка в пути API или обращение к несуществующему
# эндпоинту молча превращалось бы в 200 с HTML вместо честного 404, маскируя реальную ошибку
# интеграции.
_DOCS_PATHS = frozenset({"docs", "redoc", "openapi.json", "docs/oauth2-redirect"})


def spa_fallback(full_path: str):
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(404, "Not Found")
    if full_path in _DOCS_PATHS:
        # Документация выключена (иначе маршрут ответил бы раньше этого фоллбэка): честный 404, а не 200 с HTML оболочки.
        raise HTTPException(404, "Not Found")
    index = config.settings.frontend_dir / "index.html"
    if not index.is_file():
        # Фоллбэк стоит вне шлюза доступа (он закрывает только /api/*): абсолютный путь раскрыл бы любому посетителю структуру каталогов
        # сервера, поэтому в ответ он не попадает — только в журнал.
        logger.error("Файл интерфейса не найден: %s. Соберите frontend-vue (npm run build).", index)
        raise HTTPException(
            500, "Интерфейс не собран: отсутствует каталог сборки frontend-vue/dist. Выполните npm run build в каталоге frontend-vue."
        )
    return FileResponse(index, media_type="text/html; charset=utf-8")


def create_app(settings: config.Settings | None = None) -> FastAPI:
    """Собирает приложение: мидлвари, роутеры, обработчики ошибок, раздача интерфейса.

    ``settings`` задаёт то, что фиксируется при сборке: адреса документации API, допустимые Host/клиенты/origin, предел тела запроса.
    Не задан — ``config.settings``. Значения, которые код читает в момент запроса, берутся из ``config.settings``
    (так тесты подменяют их через ``override_settings``), поэтому второе приложение с другими настройками сборки
    независимо от первого по мидлварям и маршрутам, но не по текущим значениям настроек.

    В ``application.state``: ``settings`` — использованные настройки, ``allowed_client_networks`` — разобранный
    INFRA_REGISTRY_ALLOWED_CLIENTS (неверная запись — ValueError при сборке: приложение не должно молча стартовать с «открытым» доступом
    из-за опечатки), ``runtime`` — реестр процессного состояния (services/runtime.AppRuntime).

    Пример: ``create_app(dataclasses.replace(config.settings, enable_docs=True))`` — приложение с открытой документацией API."""
    settings = settings or config.settings
    allowed_client_networks = parse_client_networks(settings.allowed_clients)
    # Документация API выключена по умолчанию (settings.enable_docs): None вместо адреса снимает сами маршруты.
    application = FastAPI(
        title="РИС — Реестр ИТ-инфраструктуры",
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url="/redoc" if settings.enable_docs else None,
        openapi_url="/openapi.json" if settings.enable_docs else None,
    )
    application.state.settings = settings
    application.state.allowed_client_networks = allowed_client_networks
    application.state.runtime = AppRuntime()

    application.add_middleware(AuthGateMiddleware)
    install_http_security(
        application,
        allowed_hosts=settings.allowed_hosts,
        cors_origins=settings.cors_allowed_origins,
        allowed_clients=allowed_client_networks,
        trust_forwarded_host=forwarded_host_trusted(settings.forwarded_allow_ips),
        max_body_bytes=settings.max_request_body_bytes,
        accept_ip_hosts=settings.accept_ip_hosts,
    )
    # Сжатие ответов — между защитой HTTP и заголовками безопасности: отказы внешних слоёв (400/403/413) крошечные и не сжимаются, а
    # заголовки безопасности ставятся уже на сжатый ответ (services/gzip_responses.py).
    application.add_middleware(SelectiveGZipMiddleware)
    # Заголовки безопасности — САМЫЙ внешний слой: после install_http_security, потому что последний добавленный
    # слой в Starlette стоит снаружи. Так их получают и ответы, которые формируют внутренние слои сами (400 по Host, 403 по клиенту и
    # origin, 413).
    application.add_middleware(SecurityHeadersMiddleware)
    application.include_router(auth_router)
    application.include_router(preferences_router)
    application.include_router(system_router)
    application.include_router(consistency_router)
    application.include_router(listings_router)
    application.include_router(vms_router)
    application.include_router(vlan_router)
    application.include_router(reports_router)
    application.include_router(device_stacks_router)
    application.include_router(frontend_assets_router)
    application.include_router(devices_router)
    application.include_router(resources_router)
    application.include_router(port_config_router)
    application.include_router(port_sync_router)
    application.include_router(audit_log_router)
    application.include_router(backup_settings_router)
    application.include_router(report_builder_router)
    application.include_router(diagrams_router)

    # 422 при ошибке разбора запроса — строкой на русском, как остальные 422 приложения (по умолчанию FastAPI отдаёт список объектов).
    application.add_exception_handler(RequestValidationError, request_validation_handler)
    # Схема OpenAPI описывает те же ответы, что отдают обработчики: 422 — строкой, 413 — для операций с телом.
    install_error_formats(application, max_body_bytes=settings.max_request_body_bytes)
    application.add_exception_handler(ReferencedRecordError, referenced_record_handler)
    application.add_exception_handler(DataError, data_error_handler)
    application.add_exception_handler(OperationalError, operational_error_handler)

    # Vue-фронтенд (frontend-vue/dist) — единственный UI, см. FRONTEND_DIR в config.py. Vite кладёт
    # хэшированные JS/CSS-чанки в assets/ и ссылается на них абсолютными путями '/assets/...'
    # (см. frontend-vue/vite.config.ts и собранный dist/index.html).
    assets_dir = settings.frontend_dir / "assets"
    if assets_dir.is_dir():
        application.mount("/assets", StaticFiles(directory=assets_dir), name="vue-assets")
    # SPA-фоллбэк регистрируется САМЫМ ПОСЛЕДНИМ (см. комментарий у spa_fallback): иначе он перехватывал бы более специфичные пути.
    application.add_api_route("/{full_path:path}", spa_fallback, methods=["GET"], include_in_schema=False)
    return application


app = create_app()  # цель запуска: uvicorn app.main:app
