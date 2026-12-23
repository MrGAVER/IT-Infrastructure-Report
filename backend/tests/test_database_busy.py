"""Код-ревью 2.164.0, п. 6: блокировка SQLite — ожидание 15 с и ответ 503 с Retry-After, а не 500.

Параллельные записи из сети (INFRA_REGISTRY_ALLOWED_CLIENTS, EXE-режим) упираются в блокировку файла SQLite. Драйвер ждёт 5 с и
отвечает «database is locked»; необработанное, оно превращалось в 500.

Запуск: pytest backend/tests/test_database_busy.py -v
"""

from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError

from app import main as app_main
from app.db import SQLITE_BUSY_TIMEOUT_MS, configure_sqlite_connection, get_db
from app.error_handlers import DATABASE_BUSY_MESSAGE, is_database_locked

LIST_URL = "/api/v1/resources/manufacturers"


def _operational_error(message: str) -> OperationalError:
    return OperationalError("INSERT INTO t VALUES (1)", {}, sqlite3.OperationalError(message))


class _FailingSession:
    """Сессия, любая операция которой падает заданной ошибкой БД (как при занятом файле SQLite)."""

    def __init__(self, error: Exception):
        self._error = error

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise self._error

        return fail


@pytest.fixture()
def failing_db(client, monkeypatch):
    def install(error: Exception) -> None:
        def failing_get_db():  # генератор, а не lambda: FastAPI различает зависимости-генераторы по типу функции
            yield _FailingSession(error)

        monkeypatch.setitem(app_main.app.dependency_overrides, get_db, failing_get_db)

    return install


def test_every_sqlite_connection_waits_for_the_lock_long_enough():
    connection = sqlite3.connect(":memory:")
    try:
        configure_sqlite_connection(connection)
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == SQLITE_BUSY_TIMEOUT_MS == 15_000
    finally:
        connection.close()


def test_a_locked_database_answers_503_with_retry_after(client, failing_db):
    failing_db(_operational_error("database is locked"))

    response = client.get(LIST_URL)

    assert response.status_code == 503
    assert response.json() == {"detail": DATABASE_BUSY_MESSAGE}
    assert response.headers["Retry-After"] == "2"
    assert "INSERT" not in response.text  # текст драйвера и SQL клиенту не показываются


def test_a_locked_table_is_also_busy(client, failing_db):
    failing_db(_operational_error("database table is locked"))
    assert client.get(LIST_URL).status_code == 503


def test_another_operational_error_is_still_a_server_error(client, failing_db):
    failing_db(_operational_error("unable to open database file"))
    with pytest.raises(OperationalError, match="unable to open database file"):
        client.get(LIST_URL)  # TestClient поднимает необработанное исключение сервера — это и есть прежний 500


def test_the_real_driver_message_is_recognised(tmp_path):
    """Настоящая блокировка файла, а не придуманный текст: второй писатель получает ошибку, которую узнаёт обработчик."""
    engine = create_engine(f"sqlite:///{tmp_path / 'busy.db'}", future=True)
    event.listen(engine, "connect", lambda dbapi_connection, _record: configure_sqlite_connection(dbapi_connection))
    try:
        with engine.begin() as setup:
            setup.execute(text("CREATE TABLE t (id INTEGER)"))
        holder = engine.connect()
        holder.exec_driver_sql("BEGIN IMMEDIATE")
        waiter = engine.connect()
        waiter.exec_driver_sql("PRAGMA busy_timeout=50")  # в тесте ждать 15 с незачем
        with pytest.raises(OperationalError) as caught:
            waiter.exec_driver_sql("BEGIN IMMEDIATE")
        assert is_database_locked(caught.value)
        waiter.close()
        holder.rollback()
        holder.close()
    finally:
        engine.dispose()
