from __future__ import annotations
import logging
from contextlib import asynccontextmanager
from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import OperationalError, ProgrammingError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from . import config
from .config import APP_VERSION, ensure_data_dirs
from .api.audit_log import router as audit_log_router
from .api.backup_settings import router as backup_settings_router
from .api.auth import router as auth_router
from .api.consistency import router as consistency_router
from .api.device_stacks import router as device_stacks_router
from .api.cascade import router as cascade_router
from .api.catalog_usage import router as catalog_usage_router
from .api.devices import router as devices_router
from .api.information_systems import router as information_systems_router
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
from .error_handlers import install_error_handlers
from .spa import install_frontend
from .startup_checks import run_startup_checks
from .services.auth import AuthGateMiddleware, get_or_create_auth_settings
from .services.auth.security_headers import SecurityHeadersMiddleware
from .services.backup_scheduler import BackupScheduler
from .services.body_limit import BodySizeLimitMiddleware
from .services.catalogs import seed_defaults
from .services.csrf_guard import SameOriginGuardMiddleware, forwarded_host_trusted
from .services.gzip_responses import SelectiveGZipMiddleware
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
from .services.request_text import CleanRequestTextMiddleware
from .services.request_path import RepeatedPrefixMiddleware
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
    prepare_data_on_startup()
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


def prepare_data_on_startup() -> None:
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
        run_startup_checks(auth_settings.enabled, ALLOWED_CLIENT_NETWORKS)
    finally:
        session.close()


# Порядок подключения значим: при совпадении путей запрос получает маршрут, подключённый раньше.
_ROUTERS: tuple[APIRouter, ...] = (
    auth_router,
    preferences_router,
    system_router,
    consistency_router,
    listings_router,
    vms_router,
    vlan_router,
    reports_router,
    device_stacks_router,
    frontend_assets_router,
    devices_router,
    information_systems_router,
    cascade_router,
    catalog_usage_router,
    resources_router,
    port_config_router,
    port_sync_router,
    audit_log_router,
    backup_settings_router,
    report_builder_router,
    diagrams_router,
)


def _new_application(settings: config.Settings) -> FastAPI:
    # Документация API выключена по умолчанию (settings.enable_docs): None вместо адреса снимает сами маршруты.
    return FastAPI(
        title="РИС — Реестр ИТ-инфраструктуры",
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if settings.enable_docs else None,
        redoc_url="/redoc" if settings.enable_docs else None,
        openapi_url="/openapi.json" if settings.enable_docs else None,
    )


def _register_middleware(application: FastAPI, settings: config.Settings, allowed_client_networks: list[IPNetwork]) -> None:
    """Слои от внутреннего к внешнему: последний добавленный в Starlette стоит снаружи."""
    # Самый внутренний слой: тело читается и чистится только после всех проверок доступа.
    application.add_middleware(CleanRequestTextMiddleware)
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
    # Заголовки безопасности — после install_http_security, чтобы стоять снаружи него: так их получают и ответы, которые формируют
    # внутренние слои сами (400 по Host, 403 по клиенту и origin, 413).
    application.add_middleware(SecurityHeadersMiddleware)
    # Снаружи всех: путь приводится к одному виду прежде, чем его прочтёт любая проверка (services/request_path.py).
    application.add_middleware(RepeatedPrefixMiddleware)


def _register_error_formats(application: FastAPI, settings: config.Settings) -> None:
    # 422 при ошибке разбора запроса — строкой на русском, как остальные 422 приложения (по умолчанию FastAPI отдаёт список объектов).
    application.add_exception_handler(RequestValidationError, request_validation_handler)
    # Схема OpenAPI описывает те же ответы, что отдают обработчики: 422 — строкой, 413 — для операций с телом.
    install_error_formats(application, max_body_bytes=settings.max_request_body_bytes)
    install_error_handlers(application)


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
    application = _new_application(settings)
    application.state.settings = settings
    application.state.allowed_client_networks = allowed_client_networks
    application.state.runtime = AppRuntime()

    _register_middleware(application, settings, allowed_client_networks)
    for router in _ROUTERS:
        application.include_router(router)
    _register_error_formats(application, settings)
    install_frontend(application, settings.frontend_dir)  # самым последним: SPA-фоллбэк ловит всё, что не подошло другим маршрутам
    return application


app = create_app()  # цель запуска: uvicorn app.main:app
