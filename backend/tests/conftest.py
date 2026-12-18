"""
Общие фикстуры pytest для интеграционных тестов (test_api.py и подобных).

В отличие от test_reporting.py / test_report_builder.py (используют облегчённый
mock_sqlalchemy.py, чтобы не требовать установленных зависимостей), эти тесты требуют
реально установленных fastapi/sqlalchemy/httpx (см. backend/requirements-dev.txt) и
используют настоящую SQLAlchemy-сессию на in-memory SQLite, а также fastapi.TestClient —
то есть проверяют реальные запросы, FK-констрейнты и полный путь через HTTP-слой,
а не только бизнес-логику форматирования.

Запуск:  pip install -r backend/requirements-dev.txt && pytest backend/tests -v
"""

from __future__ import annotations

import http.cookiejar
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# Must be set before importing app.config/app.db, which read these at import time.
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
# Keeps generated reports (see TestReports in test_api.py) out of the real project
# directory/reports folder — config.settings.report_dir defaults to <project>/reports otherwise.
os.environ.setdefault("INFRA_REGISTRY_DATA_DIR", tempfile.mkdtemp(prefix="infra_registry_tests_"))
# TrustedHostMiddleware (app/main.py) по умолчанию пускает только localhost/127.0.0.1, а TestClient ходит на
# Host: testserver — разрешаем его явно, как оператор разрешил бы своё имя хоста.
os.environ.setdefault("INFRA_REGISTRY_ALLOWED_HOSTS", "testserver,localhost,127.0.0.1")

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from skip_budget import POSTGRES_ONLY_REASON, SQLITE_ONLY_REASON, pytest_sessionfinish  # noqa: F401  (хук бюджета пропусков)
from ci_annotations import pytest_terminal_summary  # noqa: F401  (имена упавших тестов — в аннотации проверки Actions)
from settings_support import settings_override


# Серверный режим приложения работает на PostgreSQL (docker-compose.yml), а по умолчанию тесты идут на SQLite.
# INFRA_REGISTRY_TEST_DATABASE_URL переключает ВСЕ фикстуры ниже на PostgreSQL, например:
#   INFRA_REGISTRY_TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/infra_test pytest backend/tests
# База должна быть пустой и принадлежать тестам: схема пересоздаётся при старте, а между тестами все таблицы
# очищаются (TRUNCATE ... CASCADE). Тесты, которым нужна именно SQLite (миграции на файле-БД), помечены
# @pytest.mark.sqlite_only и при этом режиме пропускаются, а тесты с @pytest.mark.postgres_only — наоборот,
# выполняются только в нём.
#
# По умолчанию схема PostgreSQL создаётся из моделей (create_all). INFRA_REGISTRY_TEST_SCHEMA=migrations собирает
# её цепочкой миграций Alembic (`alembic upgrade head`) — как при первом запуске docker-compose; так проверяется, что
# приложение работает на схеме, которую получат реальные установки, а не только на «идеальной» схеме из моделей.
TEST_DATABASE_URL = os.environ.get("INFRA_REGISTRY_TEST_DATABASE_URL", "").strip()
IS_POSTGRES = TEST_DATABASE_URL.startswith("postgresql")
SCHEMA_FROM_MIGRATIONS = os.environ.get("INFRA_REGISTRY_TEST_SCHEMA", "").strip() == "migrations"


def pytest_configure(config):
    config.addinivalue_line("markers", "sqlite_only: тест зависит от SQLite и пропускается при INFRA_REGISTRY_TEST_DATABASE_URL")
    config.addinivalue_line(
        "markers", "slow: замер времени/нагрузочная проверка; по умолчанию выполняется, исключить можно ключом -m 'not slow'"
    )
    config.addinivalue_line("markers", "postgres_only: тест требует PostgreSQL и выполняется только при INFRA_REGISTRY_TEST_DATABASE_URL")
    config.addinivalue_line(
        "markers",
        "real_password_hashing: тест проверяет боевое число итераций PBKDF2 — ускорение хеширования в тестах "
        "(см. _fast_password_hashing) отключается",
    )


def pytest_collection_modifyitems(config, items):
    # Причины — константы skip_budget: плагин не считает эти пропуски «неожиданными» (ИА-08 код-ревью r3).
    if IS_POSTGRES:
        skip = pytest.mark.skip(reason=SQLITE_ONLY_REASON)
        marker = "sqlite_only"
    else:
        skip = pytest.mark.skip(reason=POSTGRES_ONLY_REASON)
        marker = "postgres_only"
    for item in items:
        if marker in item.keywords:
            item.add_marker(skip)


def _worker_database_url(url: str, worker_id: str | None) -> URL:
    """Адрес базы для процесса pytest-xdist: у каждого рабочего процесса своя база `<база>_<gwN>` на том же сервере.

    Тесты очищают общую базу (TRUNCATE) после каждого теста, поэтому параллельные процессы на одной базе мешали бы друг другу.
    Без xdist (`worker_id` пуст) или в управляющем процессе — исходный адрес без изменений."""
    parsed = make_url(url)
    if not worker_id or worker_id == "master":
        return parsed
    return parsed.set(database=f"{parsed.database}_{worker_id}")


def _recreate_database(admin_url: str, name: str) -> None:
    """Пустая база `name` на сервере `admin_url`: прежняя (от оборванного прогона) удаляется принудительно."""
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
    try:
        quoted = admin.dialect.identifier_preparer.quote(name)
        with admin.connect() as connection:
            connection.exec_driver_sql(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)")
            connection.exec_driver_sql(f"CREATE DATABASE {quoted}")
    finally:
        admin.dispose()


def _drop_database(admin_url: str, name: str) -> None:
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f"DROP DATABASE IF EXISTS {admin.dialect.identifier_preparer.quote(name)} WITH (FORCE)")
    finally:
        admin.dispose()


@pytest.fixture(scope="session")
def _postgres_engine():
    """Один движок PostgreSQL на весь прогон (при xdist — на рабочий процесс, со своей базой); схема создаётся заново — из моделей
    (как create_all у SQLite-фикстуры) или, при INFRA_REGISTRY_TEST_SCHEMA=migrations, цепочкой миграций Alembic."""
    from app.models import Base

    url = _worker_database_url(TEST_DATABASE_URL, os.environ.get("PYTEST_XDIST_WORKER"))
    own_database = url.database != make_url(TEST_DATABASE_URL).database
    if own_database:
        _recreate_database(TEST_DATABASE_URL, url.database)
    engine = create_engine(url, future=True, pool_pre_ping=True)
    try:
        if SCHEMA_FROM_MIGRATIONS:
            _rebuild_schema_with_migrations(engine)
        else:
            Base.metadata.drop_all(engine)
            Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()
        if own_database:
            _drop_database(TEST_DATABASE_URL, url.database)


def _rebuild_schema_with_migrations(engine) -> None:
    """Пустая схема public → `alembic upgrade head`. env.py читает config.settings.database_url при каждом запуске команды
    (см. tests/test_migrations_diagram.py), поэтому адрес подставляется в сам модуль на время миграции."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    with engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA IF EXISTS public CASCADE")
        connection.exec_driver_sql("CREATE SCHEMA public")
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.attributes["configure_logger"] = False
    with settings_override(database_url=engine.url.render_as_string(hide_password=False)):
        command.upgrade(cfg, "head")


_CLEANUP_FLAGS_SQL = """
SELECT EXISTS (SELECT 1 FROM pg_sequences WHERE last_value IS NOT NULL),
       EXISTS (SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE NOT t.tgisinternal AND n.nspname = 'public')
"""


def _plan_cleanup(connection, table_names: list[str]) -> tuple[str, list[str]]:
    """Как очистить базу после теста: ("truncate" | "delete", таблицы в порядке зависимостей — родители первыми).

    Раньше после каждого теста выполнялся TRUNCATE всех 66 таблиц: это перезапись файлов на диске, ~30–80 мс на тест. Теперь:
    - очищаются только непустые таблицы (проверка — один запрос, ~2 мс; изменяет тест обычно десяток таблиц, из них большую часть
      засевает сам запуск приложения);
    - если в схеме нет пользовательских триггеров, они удаляются построчно (`DELETE`, ~4 мс против ~23 мс у TRUNCATE на тех же
      таблицах). Триггеры строк (схема из миграций: owner_cleanup, is_source_guard) при DELETE срабатывали бы и могли оставить
      записи в других таблицах, поэтому там остаётся TRUNCATE, который их не вызывает;
    - использованная последовательность вернула бы в следующий тест старые значения — тогда TRUNCATE ВСЕХ таблиц с RESTART
      IDENTITY, как и раньше. Сейчас последовательностей в схеме нет (ключи — UUID/строки)."""
    used_sequence, has_triggers = connection.exec_driver_sql(_CLEANUP_FLAGS_SQL).first()
    if used_sequence:
        return "truncate", table_names
    probe = " UNION ALL ".join(f"SELECT '{name}' WHERE EXISTS (SELECT 1 FROM \"{name}\")" for name in table_names)
    non_empty = {row[0] for row in connection.exec_driver_sql(probe)}
    return ("truncate" if has_triggers else "delete"), [name for name in table_names if name in non_empty]


def _truncate_all(engine) -> None:
    from sqlalchemy.exc import DBAPIError

    from app.models import Base

    with engine.begin() as connection:
        # lock_timeout: сессия, забытая тестом внутри транзакции, не должна вешать весь прогон на очистку.
        connection.exec_driver_sql("SET LOCAL lock_timeout = '15s'")
        mode, tables = _plan_cleanup(connection, [table.name for table in Base.metadata.sorted_tables])
        if not tables:
            return
        if mode == "delete":
            try:
                with connection.begin_nested():  # точка сохранения: сбой построчного удаления не должен ломать транзакцию целиком
                    for name in reversed(tables):  # дочерние таблицы раньше родительских
                        connection.exec_driver_sql(f'DELETE FROM "{name}"')
                return
            except DBAPIError:  # например, цикл внешних ключей между непустыми таблицами — тогда как раньше
                pass
        names = ", ".join(f'"{name}"' for name in tables)
        connection.exec_driver_sql(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE")


_SQLITE_SCHEMA_TEMPLATE: tuple | None = None


def _sqlite_schema_template() -> sqlite3.Connection:
    """In-memory SQLite со схемой из моделей (create_all) — создаётся один раз на процесс и копируется в БД каждого
    теста через sqlite3.Connection.backup(). Содержимое идентично тому, что дал бы create_all() в самом тесте: DDL, индексы
    и триггеры, заданные в моделях, уже в шаблоне. Движок держим в модульной переменной, иначе соединение закрылось бы."""
    global _SQLITE_SCHEMA_TEMPLATE
    if _SQLITE_SCHEMA_TEMPLATE is None:
        from app.db import configure_sqlite_connection
        from app.models import Base

        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
        event.listen(engine, "connect", lambda dbapi_connection, _record: configure_sqlite_connection(dbapi_connection))
        Base.metadata.create_all(engine)
        _SQLITE_SCHEMA_TEMPLATE = (engine, engine.raw_connection().driver_connection)
    return _SQLITE_SCHEMA_TEMPLATE[1]


_STARTUP_IMAGE: tuple | None = None


def _startup_image() -> sqlite3.Connection:
    """In-memory SQLite со схемой из моделей и результатом стартового наполнения приложения — один раз на процесс.

    Каждый тест с `client` входит в TestClient, а lifespan приложения на пустой базе наполняет её справочниками
    (`seed_catalogs_on_startup`: сид справочников, правила согласования портов, настройки входа) — ~45 мс на тест, при тысячах
    тестов треть всего времени. Результат наполнения на пустой базе всегда один и тот же, поэтому он строится здесь настоящим кодом
    приложения (а не копией его логики — снимок не может разойтись с кодом) и копируется в пустую базу теста через
    sqlite3.Connection.backup() (~1 мс), как и шаблон схемы выше. Вход в lifespan при этом не пропускается: он идёт как обычно и
    находит всё готовым (сид повторно ничего не добавляет — его однократность отмечена в catalog_seed_markers)."""
    global _STARTUP_IMAGE
    if _STARTUP_IMAGE is None:
        import logging

        from app import main as app_main
        from app.db import configure_sqlite_connection

        schema_template = _sqlite_schema_template()
        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)

        @event.listens_for(engine, "connect")
        def _configure(dbapi_connection, _record):
            configure_sqlite_connection(dbapi_connection)
            schema_template.backup(dbapi_connection)

        original_session_factory = app_main.SessionLocal
        previously_disabled = logging.root.manager.disable
        app_main.SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
        # Предупреждения запуска (слабые секреты и т. п.) здесь не нужны: иначе они попали бы в caplog того теста, который первым
        # построил снимок, и его проверки зависели бы от порядка тестов.
        logging.disable(logging.CRITICAL)
        try:
            app_main.seed_catalogs_on_startup()
        finally:
            logging.disable(previously_disabled)
            app_main.SessionLocal = original_session_factory
        _STARTUP_IMAGE = (engine, engine.raw_connection().driver_connection)  # движок держим: иначе соединение закроется
    return _STARTUP_IMAGE[1]


def _apply_startup_image_if_pristine(engine) -> sqlite3.Connection | None:
    """Кладёт стартовое наполнение в базу теста, если в неё ещё ничего не записывали.

    «Не записывали» — `total_changes == 0`: счётчик изменённых строк соединения; копирование шаблона схемы (backup) его не меняет, а
    любая вставка/правка/удаление — меняет. База с данными (тест что-то записал до создания клиента) не трогается: lifespan наполнит
    её сам, как и раньше, — например, не добавит запись по умолчанию, если справочник уже не пуст. Только in-memory SQLite из
    `db_session`; PostgreSQL и файловые базы идут прежним путём. Отключить: INFRA_REGISTRY_TEST_NO_STARTUP_IMAGE=1.

    Возвращает соединение SQLite, если снимок применён, иначе None."""
    if IS_POSTGRES or os.environ.get("INFRA_REGISTRY_TEST_NO_STARTUP_IMAGE") or engine.url.database not in (None, "", ":memory:"):
        return None
    connection = engine.raw_connection()
    try:
        driver_connection = connection.driver_connection
        if driver_connection.total_changes != 0 or driver_connection.in_transaction:
            return None
        _startup_image().backup(driver_connection)
        return driver_connection
    finally:
        connection.close()


@pytest.fixture()
def db_session(request):
    """Свежая БД на каждый тест: in-memory SQLite (по умолчанию) или очищенный PostgreSQL (см. выше).

    SQLite: изолированный engine, а не общий app.db.engine, чтобы тесты не делили состояние друг с другом.
    poolclass=StaticPool заставляет SQLAlchemy держать одно и то же физическое соединение —
    без этого каждое новое соединение к 'sqlite:///:memory:' получает СВОЮ отдельную пустую БД,
    и созданные здесь таблицы были бы не видны внутри запросов, сделанных через TestClient."""
    if IS_POSTGRES:
        engine = request.getfixturevalue("_postgres_engine")
        _truncate_all(engine)
        SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
        session = SessionFactory()
        try:
            yield session
        finally:
            session.close()
        return

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    schema_template = _sqlite_schema_template()

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection, _record):
        # Тот же набор настроек, что у боевого движка (FK + Unicode-aware LOWER, см. app/db.py).
        from app.db import configure_sqlite_connection

        configure_sqlite_connection(dbapi_connection)
        # Схема из моделей берётся копией готового шаблона, а не create_all() на каждый тест (~25 мс × тысячи тестов).
        schema_template.backup(dbapi_connection)

    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    session = SessionFactory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def sql_log(db_session):
    """Список текстов всех SQL-запросов, выполненных через db_session.engine, пока фикстура
    активна — используется регрессионными тестами на N+1 (TestNPlusOneRegressions в test_api.py),
    которые проверяют, что запросы к конкретным таблицам не растут пропорционально размеру
    входных данных (число портов устройства, число участников VLAN-домена и т.п.)."""
    statements: list[str] = []
    engine = db_session.get_bind()

    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", _before_cursor_execute)


@pytest.fixture(autouse=True)
def _fast_password_hashing(request, monkeypatch):
    """PBKDF2 на 600 000 итераций — ~0,3–0,4 с на каждое хеширование и проверку пароля; тесты авторизации делают их сотни.
    Корректность алгоритма от числа итераций не зависит (формат хеша самоописывающийся), поэтому в тестах итераций мало.
    Тесты, которым нужно именно боевое значение, помечаются @pytest.mark.real_password_hashing."""
    if request.node.get_closest_marker("real_password_hashing"):
        return
    from app.services.auth import passwords as passwords_module

    monkeypatch.setattr(passwords_module, "PBKDF2_ITERATIONS", 1_000)  # читает hash_password/needs_rehash — патч на модуле паролей


@pytest.fixture(autouse=True)
def _isolated_audit_archive_dir(tmp_path, override_settings):
    """Каждому тесту — свой каталог отчётов: `config.settings.report_dir` указывает в его временную папку.

    Раньше изолировался только архив журнала аудита `<report_dir>/audit/` (services/audit_archive.py): только он читал
    `config.settings.report_dir` в момент вызова, а эндпоинты отчётов держали собственные копии значения, взятые при импорте, и писали в
    общий каталог сессии. Теперь источник один (`config.settings`), и изолированы и архив, и отчёты: файлы одного теста не попадают
    в проверки другого, а ручной запуск набора не оставляет мусора в `reports/audit/` проекта. Тесты, которые ищут созданные файлы,
    читают `config.settings.report_dir` в момент вызова, а не `config.settings.report_dir` (псевдоним хранит неизменённый путь сессии)."""
    override_settings(report_dir=tmp_path / "reports")


@pytest.fixture(scope="session", autouse=True)
def _reuse_alembic_upgrades_on_empty_sqlite(tmp_path_factory):
    """`alembic upgrade <ревизия>` на пустой файловой SQLite занимает 1–2 с (десятки миграций), а тесты миграций строят такую
    БД ~250 раз. Результат для пустой базы детерминирован, поэтому он запоминается один раз на процесс (ключ — ревизия и
    расположение скриптов) и дальше копируется файлом (~1 мс). Кэш применяется только когда файл БД ещё пуст/не существует:
    повторные upgrade поверх данных теста, downgrade и PostgreSQL идут как есть. Отключить: INFRA_REGISTRY_TEST_NO_UPGRADE_CACHE=1."""
    if IS_POSTGRES or os.environ.get("INFRA_REGISTRY_TEST_NO_UPGRADE_CACHE"):
        yield
        return

    import app.config as app_config
    from alembic import command

    original_upgrade = command.upgrade
    cache_dir = tmp_path_factory.mktemp("alembic_upgrade_cache")
    cached_files: dict[tuple, Path] = {}

    def _empty_sqlite_file() -> Path | None:
        url = make_url(app_config.settings.database_url)
        if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
            return None
        path = Path(url.database)
        return path if not path.exists() or path.stat().st_size == 0 else None

    def upgrade_with_cache(config, revision, sql=False, tag=None):
        target = _empty_sqlite_file()
        if sql or tag is not None or target is None or not isinstance(revision, str):
            return original_upgrade(config, revision, sql=sql, tag=tag)
        key = (revision, config.get_main_option("script_location"), config.get_main_option("version_locations"))
        cached = cached_files.get(key)
        if cached is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cached, target)
            return None
        result = original_upgrade(config, revision, sql=sql, tag=tag)
        leftovers = [target.with_name(target.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
        if target.exists() and not any(path.exists() for path in leftovers):
            stored = cache_dir / f"{len(cached_files)}.db"
            shutil.copyfile(target, stored)
            cached_files[key] = stored
        return result

    command.upgrade = upgrade_with_cache
    try:
        yield
    finally:
        command.upgrade = original_upgrade


@pytest.fixture(autouse=True)
def _reset_runtime_state(monkeypatch):
    """Процессное состояние (services/runtime.AppRuntime): троттлинг входа, счётчик неверных токенов установки, кэш планов согласования,
    кэш экспортов и кэш флага «аутентификация включена» — одним вызовом.

    Всё это общее для процесса, а БД у каждого теста своя: без сброса неудачные входы одного теста влияли бы на следующие (ключ — пара
    «IP + логин», а IP у всех тестов один; счётчик по адресу накапливал бы неудачи и после порога давал бы 429), у пустых планов
    согласования один и тот же хеш, а закэшированный экспорт с подменённым сериализатором достался бы следующему тесту.
    Чистятся экземпляры, назначенные на момент вызова; тест, подменивший экземпляр (monkeypatch), возвращает исходный сам.

    Часы кэша флага заморожены: иначе тесты, сравнивающие число SQL-запросов двух соседних запросов (test_connection_query,
    test_code_review_correctness), зависели бы от того, истёк ли TTL между ними, — на медленном прогоне с покрытием нерегулярно
    получали бы лишний SELECT настроек. Срок действия и сброс проверяет test_auth_flag_cache.py на своих часах."""
    from app.services.auth import settings as settings_module
    from app.services.runtime import AppRuntime

    monkeypatch.setattr(settings_module, "_flag_clock", lambda: 0.0)  # кэш и его часы живут в модуле настроек
    runtime = AppRuntime()
    runtime.reset()
    yield
    runtime.reset()


@pytest.fixture()
def override_settings(monkeypatch):
    """Подменяет поля `config.settings` на время теста: `override_settings(report_max_files=3)`.

    Единственный правильный способ менять настройки в тестах модулей, которые читают `config.settings.<поле>` в момент вызова
    (код-ревью 2026-12-02, п. 15: два источника правды — `settings` и модульные псевдонимы — допускали рассинхрон «тест подменил
    псевдоним, а модуль прочитал settings»). Модули, ещё импортирующие псевдонимы по значению, по-прежнему подменяют их напрямую
    (см. ALLOWED в test_review_p3_config_aliases.py); по мере перевода модуля на settings его строка уходит из ALLOWED,
    а тесты — на эту фикстуру.
    """
    import dataclasses

    from app import config

    def apply(**changes):
        monkeypatch.setattr(config, "settings", dataclasses.replace(config.settings, **changes))

    return apply


@pytest.fixture()
def client_factory(db_session, monkeypatch):
    """Фабрика TestClient с app.db.get_db, подменённым на фикстурную сессию/движок выше, чтобы
    тесты не трогали настоящий infra_registry.db и не зависели друг от друга по данным.

    app.main.lifespan() вызывает seed_defaults() через собственный SessionLocal(), а не через
    get_db (это не FastAPI-зависимость) — поэтому его тоже подменяем на фабрику, привязанную
    к тому же engine, что и db_session, иначе стартовый seed уйдёт в другую БД.

    app.services.auth.gate.AuthGateMiddleware — из того же теста: это ASGI-мидлварь, а не
    FastAPI Depends, поэтому dependency_overrides её не касается; она открывает сессии через
    app.db.SessionLocal() (см. комментарий в services/auth/gate.py про `from X import Y`), которую
    подменяем здесь же на ту же тестовую фабрику.

    Адрес клиента задаётся параметром: первичная настройка аутентификации (см.
    services/auth/guards.require_admin) доступна только с localhost, поэтому по умолчанию — 127.0.0.1, а
    тесты «удалённого» доступа просят другой адрес."""
    from fastapi.testclient import TestClient

    from app import db as app_db
    from app import main as app_main
    from app.db import get_db

    test_session_factory = sessionmaker(bind=db_session.get_bind(), autoflush=False, autocommit=False, expire_on_commit=False)
    monkeypatch.setattr(app_main, "SessionLocal", test_session_factory)
    monkeypatch.setattr(app_db, "SessionLocal", test_session_factory)
    # lifespan создаёт каталоги данных (config.ensure_data_dirs), а `_isolated_audit_archive_dir` подменяет report_dir на
    # `<tmp_path>/reports`: без заглушки этот каталог появлялся бы в tmp_path, содержимое которого проверяют тесты отчётов. Тесты,
    # которым важен сам
    # вызов, ставят свой шпион.
    monkeypatch.setattr(app_main, "ensure_data_dirs", lambda *directories: None)

    def _override_get_db():
        yield db_session

    app_main.app.dependency_overrides[get_db] = _override_get_db
    opened: list = []

    def _make(client_host: str = "127.0.0.1", *, keep_cookies: bool = False):
        pristine = _apply_startup_image_if_pristine(db_session.get_bind())
        # Прямое соединение с этого же компьютера — это и loopback-адрес, и локальное имя в Host (services/auth/guards._is_direct_localhost
        # требует оба: прокси на том же хосте делает адрес loopback-ным, но Host у него внешний). Удалённым клиентам остаётся testserver.
        base_url = "http://localhost" if client_host in {"127.0.0.1", "::1"} else "http://testserver"
        test_client = TestClient(app_main.app, base_url=base_url, client=(client_host, 50000))
        if not keep_cookies:
            # Сессионная cookie входа (код-ревью 2026-12-02, п. 3) иначе молча подставлялась бы в каждый следующий запрос клиента
            # и меняла смысл тестов «запрос без токена → 401»: они проверяют именно заголовок Authorization. Тесты cookie-сессии
            # (test_session_cookie.py) просят keep_cookies=True.
            test_client.cookies.jar.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
        test_client.__enter__()
        if pristine is not None:
            # (соединение, число изменённых строк после запуска): пока оно не выросло, база равна стартовому наполнению — на этом
            # держится снимок openapi_walk.seed_path_values.
            test_client.pristine_since_start = (pristine, pristine.total_changes)
        opened.append(test_client)
        return test_client

    try:
        yield _make
    finally:
        for test_client in reversed(opened):
            test_client.__exit__(None, None, None)
        app_main.app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def client(client_factory):
    return client_factory()
