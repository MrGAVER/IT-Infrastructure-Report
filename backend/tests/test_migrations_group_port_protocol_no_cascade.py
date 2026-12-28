"""Миграция a9c4e7b12d58: протокол, занятый открытыми портами групп, больше не удаляется каскадом вместе с ними.

Проверяется на SQLite: данные и индексы переживают пересборку таблиц, удаление группы по-прежнему уносит её порты,
downgrade() возвращает каскад, «висячая» ссылка останавливает миграцию с понятным сообщением.

Запуск: pytest backend/tests/test_migrations_group_port_protocol_no_cascade.py -v
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from migration_support import insert_row, migrate

PRE_REVISION = "e3a7c5d1b946"
REVISION = "a9c4e7b12d58"
TABLES = ("interface_group_open_ports", "interface_group_subinterface_open_ports")


@pytest.fixture()
def database(tmp_path):
    url = f"sqlite:///{tmp_path / 'migration.db'}"
    migrate(url, PRE_REVISION)
    engine = sa.create_engine(url)
    yield url, engine
    engine.dispose()


def _seed(engine) -> dict[str, str]:
    """Группа с открытым портом и подинтерфейс группы с открытым портом — оба на одном протоколе."""
    with engine.begin() as conn:
        protocol = insert_row(conn, "protocol_port_catalogs", port=64030, protocol_type="TEST")
        group = insert_row(conn, "interface_groups")
        subinterface = insert_row(conn, "interface_group_subinterfaces", group_id=group)
        insert_row(conn, TABLES[0], group_id=group, protocol_catalog_id=protocol)
        insert_row(conn, TABLES[1], subinterface_id=subinterface, protocol_catalog_id=protocol)
    return {"protocol": protocol, "group": group}


def _count(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.scalar(sa.text(f"SELECT COUNT(*) FROM {table}"))


def _execute(engine, statement: str, **params) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("PRAGMA foreign_keys=ON"))
        conn.execute(sa.text(statement), params)


def _indexes(engine) -> dict[str, set[str]]:
    inspector = sa.inspect(engine)
    return {table: {index["name"] for index in inspector.get_indexes(table)} for table in TABLES}


def test_upgrade_keeps_data_and_blocks_protocol_deletion(database):
    url, engine = database
    ids = _seed(engine)
    indexes = _indexes(engine)

    migrate(url, REVISION)

    assert [_count(engine, table) for table in TABLES] == [1, 1]
    assert _indexes(engine) == indexes
    with pytest.raises(sa.exc.IntegrityError):
        _execute(engine, "DELETE FROM protocol_port_catalogs WHERE id = :id", id=ids["protocol"])
    _execute(engine, "DELETE FROM interface_groups WHERE id = :id", id=ids["group"])
    assert [_count(engine, table) for table in TABLES] == [0, 0]


def test_downgrade_restores_cascade(database):
    url, engine = database
    ids = _seed(engine)
    migrate(url, REVISION)

    migrate(url, PRE_REVISION, downgrade=True)

    assert [_count(engine, table) for table in TABLES] == [1, 1]
    _execute(engine, "DELETE FROM protocol_port_catalogs WHERE id = :id", id=ids["protocol"])
    assert [_count(engine, table) for table in TABLES] == [0, 0]


def test_orphan_rows_stop_the_migration_with_a_readable_message(database):
    url, engine = database
    ids = _seed(engine)
    with engine.begin() as conn:  # внешние ключи выключены — так «висячую» ссылку оставляет правка сторонним инструментом
        conn.execute(sa.text("DELETE FROM protocol_port_catalogs WHERE id = :id"), {"id": ids["protocol"]})

    with pytest.raises(RuntimeError, match="interface_group_open_ports: 1"):
        migrate(url, REVISION)

    assert [_count(engine, table) for table in TABLES] == [1, 1]
