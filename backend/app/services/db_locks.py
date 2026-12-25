"""Блокировки для схемы «прочитал → проверил → записал».

| СУБД       | Что защищает                                                                                            |
|------------|---------------------------------------------------------------------------------------------------------|
| SQLite     | lock_for_write(): блокировка записи всей базы (BEGIN IMMEDIATE) до чтения, по которому принимается      |
|            | решение. FOR UPDATE здесь не существует, а pysqlite сам открывает транзакцию только перед первой записью |
| PostgreSQL | блокировки строк (FOR UPDATE); для «такой записи ещё нет» — lock_key_for_write()                        |

Правило: функция, которая читает и по прочитанному пишет, начинается с lock_for_write(session) — до первого обращения к сессии
(это проверяет tests/test_write_lock_coverage.py). Блокировка держится до commit, rollback или закрытия сессии. Другие писатели всё
это время ждут (до db.SQLITE_BUSY_TIMEOUT_MS, затем 503), поэтому долгую работу, не читающую базу (хеширование пароля), выполняют
до вызова. Чтение других запросов блокировка не задерживает.

Объекты, загруженные в сессию ДО вызова, остаются снимком до блокировки: перечитайте их (session.get(..., populate_existing=True)).
"""

from __future__ import annotations

import sqlite3
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def lock_for_write(session: Session) -> None:
    """SQLite: занимает блокировку записи, если транзакция ещё не начата. Повторный вызов и PostgreSQL — без действия.

    Пример:
        lock_for_write(session)
        obj = session.get(Model, item_id, with_for_update=True)  # решение принимается по актуальной строке
    """
    if session.get_bind().dialect.name != "sqlite":
        return
    connection = session.connection()
    dbapi_connection = cast("sqlite3.Connection", connection.connection.dbapi_connection)
    if not dbapi_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def lock_key_for_write(session: Session, key: str) -> None:
    """PostgreSQL: advisory-блокировка по строковому ключу до конца транзакции — для проверки уникальности без ограничения в БД:
    FOR UPDATE не может заблокировать ещё не существующую строку. На SQLite достаточно lock_for_write().

    Пример: lock_key_for_write(session, "device-name:core-sw")
    """
    if session.get_bind().dialect.name == "postgresql":
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext(key))))
