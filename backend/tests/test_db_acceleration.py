"""Приёмы, ускоряющие сам тестовый набор (backend/tests/conftest.py): их тесты, чтобы ускорение не меняло результат тестов.

1. Каждому процессу pytest-xdist — своя база PostgreSQL (`<база>_<gwN>`), иначе очистка между тестами мешала бы соседям.
2. После теста на PostgreSQL очищаются только непустые таблицы (а при использованной последовательности — все, как раньше).
3. SQLite: стартовое наполнение приложения берётся из снимка, построенного настоящим кодом приложения, и только для нетронутой базы.

Запуск: pytest backend/tests/test_db_acceleration.py -v   (PostgreSQL-часть: INFRA_REGISTRY_TEST_DATABASE_URL)
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable

import conftest as suite
import openapi_walk
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as app_main
from app.models import Base, Building, Department


# --- 1. база на процесс xdist ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("worker_id", "expected_database"),
    [("gw3", "infra_test_gw3"), ("gw0", "infra_test_gw0"), (None, "infra_test"), ("", "infra_test"), ("master", "infra_test")],
)
def test_each_xdist_worker_gets_its_own_database_and_no_xdist_keeps_the_given_one(worker_id, expected_database):
    url = suite._worker_database_url("postgresql+psycopg://infra:p%40ss@db-host:5433/infra_test", worker_id)

    assert url.database == expected_database
    # всё остальное в адресе (пароль со спецсимволом, хост, порт, драйвер) остаётся прежним
    assert (url.drivername, url.username, url.password, url.host, url.port) == ("postgresql+psycopg", "infra", "p@ss", "db-host", 5433)


# --- 2. выборочная очистка PostgreSQL ---------------------------------------------------------------------------------------
class _FakeResult:
    def __init__(self, rows: Iterable[tuple]) -> None:
        self._rows = list(rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _FakeConnection:
    """Отвечает на запросы `_plan_cleanup`: признаки схемы (последовательность использована, есть триггеры) и непустые таблицы."""

    def __init__(self, *, used_sequence: bool = False, has_triggers: bool = False, non_empty: tuple[str, ...] = ()) -> None:
        self.flags = (used_sequence, has_triggers)
        self.non_empty = non_empty
        self.statements: list[str] = []

    def exec_driver_sql(self, statement: str) -> _FakeResult:
        self.statements.append(statement)
        if "pg_sequences" in statement:
            return _FakeResult([self.flags])
        return _FakeResult((name,) for name in self.non_empty)


TABLES = ["buildings", "rooms", "vlans"]


def test_without_triggers_only_non_empty_tables_are_deleted_row_by_row_and_each_table_is_probed():
    connection = _FakeConnection(non_empty=("vlans", "buildings"))  # порядок ответа не важен — порядок задаёт список зависимостей

    mode, tables = suite._plan_cleanup(connection, TABLES)

    assert (mode, tables) == ("delete", ["buildings", "vlans"])
    assert all(f'FROM "{name}"' in connection.statements[-1] for name in TABLES)


def test_with_row_triggers_non_empty_tables_are_truncated_because_truncate_does_not_fire_them():
    """Триггеры при DELETE могли бы записать что-то в другие таблицы (схема из миграций: owner_cleanup) — там остаётся TRUNCATE."""
    connection = _FakeConnection(has_triggers=True, non_empty=("rooms",))

    assert suite._plan_cleanup(connection, TABLES) == ("truncate", ["rooms"])


def test_every_table_is_truncated_when_a_sequence_has_been_used():
    """Счётчик использованной последовательности вернул бы в следующий тест старые значения — как и раньше, чистится всё."""
    connection = _FakeConnection(used_sequence=True)

    assert suite._plan_cleanup(connection, TABLES) == ("truncate", TABLES)
    assert len(connection.statements) == 1  # до проверки строк дело не дошло


@pytest.mark.postgres_only
def test_postgres_cleanup_leaves_an_empty_database_in_the_workers_own_database(db_session):
    db_session.add_all([Building(name="Офис"), Department(name="ИТ")])
    db_session.commit()

    suite._truncate_all(db_session.get_bind())

    assert db_session.scalar(select(Building.id).limit(1)) is None
    assert db_session.scalar(select(Department.id).limit(1)) is None
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if worker:
        assert db_session.get_bind().url.database.endswith(f"_{worker}")


# --- 3. снимок стартового наполнения SQLite ---------------------------------------------------------------------------------
def _content(connection: sqlite3.Connection) -> dict[str, list[tuple]]:
    """Содержимое таблиц без случайных (UUID) ключей и времени записи: две независимые прогонки сида отличаются только ими."""
    result: dict[str, list[tuple]] = {}
    for table in Base.metadata.sorted_tables:
        columns = connection.execute(f'PRAGMA table_info("{table.name}")').fetchall()
        kept = [c[1] for c in columns if c[1] != "id" and not c[1].endswith("_id") and not any(t in c[2].upper() for t in ("DATE", "TIME"))]
        if not kept:
            result[table.name] = [()] * connection.execute(f'SELECT COUNT(*) FROM "{table.name}"').fetchone()[0]
            continue
        selected = ", ".join(f'"{name}"' for name in kept)
        result[table.name] = sorted(connection.execute(f'SELECT {selected} FROM "{table.name}"').fetchall(), key=repr)
    return result


@pytest.mark.sqlite_only
def test_the_image_equals_what_the_application_seeds_on_an_empty_database(monkeypatch):
    """Снимок не должен расходиться с настоящим стартом: рядом строится вторая база тем же `seed_catalogs_on_startup` напрямую."""
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
    schema_template = suite._sqlite_schema_template()

    @event.listens_for(engine, "connect")
    def _prepare(dbapi_connection, _record):
        from app.db import configure_sqlite_connection

        configure_sqlite_connection(dbapi_connection)
        schema_template.backup(dbapi_connection)

    monkeypatch.setattr(app_main, "SessionLocal", sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False))
    app_main.seed_catalogs_on_startup()

    seeded_directly = _content(engine.raw_connection().driver_connection)
    from_image = _content(suite._startup_image())

    assert from_image == seeded_directly
    assert from_image["buildings"], "в снимке есть наполнение справочников — иначе он ничего не ускоряет"
    engine.dispose()


@pytest.mark.sqlite_only
def test_a_pristine_database_gets_the_image_so_the_startup_seed_has_nothing_left_to_do(client_factory, monkeypatch):
    results: list[bool] = []
    real_seed = app_main.seed_defaults
    monkeypatch.setattr(app_main, "seed_defaults", lambda session, **kw: results.append(real_seed(session, **kw)) or results[-1])

    client_factory()

    assert results == [False]  # однократный сид уже отмечен в снимке (catalog_seed_markers)


@pytest.mark.sqlite_only
def test_a_database_with_data_is_never_overwritten_by_the_image(db_session, client_factory, monkeypatch):
    """Данные, записанные тестом до создания клиента, остаются, а стартовый сид отрабатывает по-старому (запись по умолчанию
    «Главный офис» не добавляется: справочник зданий уже не пуст)."""
    db_session.add(Building(name="Мой офис"))
    db_session.commit()
    results: list[bool] = []
    real_seed = app_main.seed_defaults
    monkeypatch.setattr(app_main, "seed_defaults", lambda session, **kw: results.append(real_seed(session, **kw)) or results[-1])

    client_factory()

    assert results == [True]
    assert db_session.scalars(select(Building.name)).all() == ["Мой офис"]


@pytest.mark.sqlite_only
def test_a_second_client_does_not_reset_what_the_first_one_wrote(db_session, client_factory):
    client_factory()
    db_session.add(Department(name="Отдел после запуска"))
    db_session.commit()

    client_factory()

    assert "Отдел после запуска" in db_session.scalars(select(Department.name)).all()


# --- 4. снимок родительских записей для обхода OpenAPI (openapi_walk.seed_path_values) --------------------------------------
def _count_posts(client, monkeypatch) -> list[str]:
    posts: list[str] = []
    real_post = client.post
    monkeypatch.setattr(client, "post", lambda url, *args, **kwargs: posts.append(url) or real_post(url, *args, **kwargs))
    return posts


@pytest.mark.sqlite_only
def test_path_values_are_copied_from_the_snapshot_without_a_single_api_call_and_point_to_real_records(db_session, client, monkeypatch):
    monkeypatch.setattr(openapi_walk, "_PATH_VALUES_SNAPSHOT", None)  # снимок строится в этом тесте, а не зависит от порядка тестов
    first = openapi_walk.seed_path_values(client)
    assert openapi_walk._PATH_VALUES_SNAPSHOT is not None
    connection = db_session.get_bind().raw_connection().driver_connection
    suite._startup_image().backup(connection)  # база снова как после запуска — как у следующего теста
    client.pristine_since_start = (connection, connection.total_changes)
    posts = _count_posts(client, monkeypatch)

    second = openapi_walk.seed_path_values(client)

    assert posts == []
    assert second == first
    assert client.get(f"/api/v1/resources/devices/{second['device_id']}").status_code == 200


@pytest.mark.sqlite_only
def test_path_values_go_through_the_api_when_something_was_written_after_the_start(db_session, client, monkeypatch):
    monkeypatch.setattr(openapi_walk, "_PATH_VALUES_SNAPSHOT", None)
    openapi_walk.seed_path_values(client)  # снимок есть, но база уже не нетронутая (записи созданы)
    posts = _count_posts(client, monkeypatch)

    openapi_walk.seed_path_values(client)

    assert posts, "на изменённой базе значения должны создаваться через API, а не подменяться снимком"


@pytest.mark.sqlite_only
def test_path_values_do_not_use_the_snapshot_for_a_client_created_on_a_database_with_data(db_session, client_factory, monkeypatch):
    monkeypatch.setattr(openapi_walk, "_PATH_VALUES_SNAPSHOT", None)
    openapi_walk.seed_path_values(client_factory())  # строит снимок на нетронутой базе
    db_session.add(Building(name="Мой офис"))
    db_session.commit()
    client = client_factory()  # второй клиент: база уже с данными, снимок стартового наполнения не применялся
    posts = _count_posts(client, monkeypatch)

    openapi_walk.seed_path_values(client)

    assert posts
