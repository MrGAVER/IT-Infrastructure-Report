"""Гонки «проверил, затем записал»: два потока, своя сессия и своё соединение у каждого.

На SQLite `FOR UPDATE` не рисуется, поэтому проверки защищает только `services/db_locks.lock_for_write` (`BEGIN IMMEDIATE` до чтения).
SQLite здесь файловая: in-memory StaticPool фикстуры `db_session` держит одно соединение на все сессии, и гонки в нём не бывает.
Те же тесты идут на PostgreSQL (`INFRA_REGISTRY_TEST_DATABASE_URL`), где работают блокировки строк и advisory-блокировка.

Пауза ставится сразу ПОСЛЕ проверки: потоки встречаются на барьере. Если запись защищена, второй поток ждёт в БД и до барьера не
доходит — первый выходит из него по тайм-ауту и фиксирует изменение.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.db import configure_sqlite_connection
from app.models import Base, Connection, PhysicalDevice, User
from app.services.auth import users
from app.services.crud import create_resource, generic, update_resource, validators
from app.services.db_locks import lock_for_write
from conftest import IS_POSTGRES

_BARRIER_TIMEOUT_SECONDS = 1.5


@pytest.fixture()
def sessions(tmp_path, request) -> Iterator[sessionmaker]:
    """Фабрика независимых сессий: PostgreSQL — очищенная тестовая база, SQLite — файл с настройками боевого движка."""
    if IS_POSTGRES:
        engine = request.getfixturevalue("db_session").get_bind()
        yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        return
    engine = create_engine(f"sqlite:///{tmp_path / 'race.db'}", connect_args={"check_same_thread": False})
    event.listen(engine, "connect", lambda dbapi_connection, _record: configure_sqlite_connection(dbapi_connection))
    Base.metadata.create_all(engine)
    try:
        yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    finally:
        engine.dispose()


def _meet_after(monkeypatch, module: Any, name: str) -> None:
    """Подменяет `module.name`: после настоящего вызова поток ждёт второго (если тот вообще может дойти)."""
    barrier = threading.Barrier(2, timeout=_BARRIER_TIMEOUT_SECONDS)
    real = getattr(module, name)

    def wrapper(*args, **kwargs):
        result = real(*args, **kwargs)
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass  # второй поток ждёт блокировку в БД — это и есть ожидаемое поведение
        return result

    monkeypatch.setattr(module, name, wrapper)


def _race(sessions: sessionmaker, *actions: Callable[[Session], object]) -> list[int]:
    """Выполняет действия одновременно; исход каждого — 200 или код HTTPException. Прочие исключения роняют тест."""

    def run(action: Callable[[Session], object]) -> int:
        with sessions() as session:
            try:
                action(session)
            except HTTPException as exc:
                return exc.status_code
            return 200

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        return sorted(future.result(timeout=60) for future in [pool.submit(run, action) for action in actions])


def _create(sessions: sessionmaker, resource: str, payload: dict[str, Any]) -> dict[str, Any]:
    with sessions() as session:
        return create_resource(resource, payload, session)


def _device_type(sessions: sessionmaker) -> str:
    category = _create(sessions, "device-categories", {"name": "Сетевое оборудование"})["id"]
    return _create(sessions, "device-types", {"name": "Коммутатор", "category_id": category})["id"]


def _device(type_id: str, system_name: str, serial: str) -> dict[str, str]:
    return {"device_type_id": type_id, "system_name": system_name, "serial_number": serial}


def _admins(sessions: sessionmaker) -> list[str]:
    with sessions() as session:
        return [users.create_user(session, username=name, password="Str0ng-Passw0rd!", role="admin").id for name in ("alice", "bob")]


def _active_admin_count(sessions: sessionmaker) -> int:
    with sessions() as session:
        return session.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))


def test_two_updates_of_one_version_give_one_success_and_one_conflict(sessions, monkeypatch):
    record = _create(sessions, "manufacturers", {"name": "Версия-0"})
    _meet_after(monkeypatch, generic, "_assert_not_stale")

    def rename(name: str) -> Callable[[Session], object]:
        payload = {"name": name, "expected_updated_at": record["updated_at"]}
        return lambda session: update_resource("manufacturers", record["id"], payload, session)

    assert _race(sessions, rename("Версия-1"), rename("Версия-2")) == [200, 409]


def test_two_admins_demoting_each_other_leave_one_admin(sessions, monkeypatch):
    first, second = _admins(sessions)
    _meet_after(monkeypatch, users, "lock_active_admins")

    def demote(user_id: str) -> Callable[[Session], object]:
        return lambda session: users.update_user(session, session.get(User, user_id), role="viewer")

    assert _race(sessions, demote(first), demote(second)) == [200, 400]
    assert _active_admin_count(sessions) == 1


def test_a_user_loaded_before_the_lock_is_reread_under_it(sessions):
    """Обработчик загружает пользователя до вызова сервиса: решение «понижаем ли админа» не должно приниматься по этому снимку."""
    first, second = _admins(sessions)
    with sessions() as session:
        users.update_user(session, session.get(User, first), role="viewer")
    with sessions() as handler:
        stale = handler.get(User, first)  # снимок: ещё viewer
        with sessions() as other:  # пока запрос идёт, роли поменялись местами
            users.update_user(other, other.get(User, first), role="admin")
            users.update_user(other, other.get(User, second), role="viewer")

        with pytest.raises(HTTPException) as refusal:
            users.update_user(handler, stale, is_active=False)

    assert refusal.value.status_code == 400
    assert _active_admin_count(sessions) == 1


def test_two_devices_with_one_system_name_need_confirmation(sessions, monkeypatch):
    kind = _device_type(sessions)
    _meet_after(monkeypatch, validators, "duplicate_system_name")

    def add(name: str) -> Callable[[Session], object]:
        return lambda session: create_resource("devices", _device(kind, name, f"SN-{name}"), session)

    assert _race(sessions, add("core-sw"), add("CORE-SW")) == [200, 409]
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(PhysicalDevice)) == 1


def test_a_port_cannot_be_taken_in_two_roles_at_once(sessions, monkeypatch):
    """Порт Q в одном запросе — назначение, в другом — источник: уникальные индексы по одной колонке такую пару не ловят."""
    kind = _create(sessions, "connection-types", {"name": "Медь"})["id"]
    device_kind = _device_type(sessions)
    ports = []
    for name in ("a", "q", "c"):
        device = _create(sessions, "devices", _device(device_kind, f"dev-{name}", f"SN-{name}"))["id"]
        ports.append(_create(sessions, "interfaces", {"physical_device_id": device, "name": "Gi0/1"})["id"])
    _meet_after(monkeypatch, validators, "validate_connection")

    def connect(source: str, destination: str) -> Callable[[Session], object]:
        payload = {"source_interface_id": source, "destination_interface_id": destination, "connection_type_id": kind}
        return lambda session: create_resource("connections", payload, session)

    a, q, c = ports
    assert _race(sessions, connect(a, q), connect(q, c)) == [200, 409]
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Connection)) == 1


def test_a_busy_database_refuses_the_writer_instead_of_reading_a_stale_row(sessions):
    """Пока другой писатель не закончил, читать «для решения» нельзя: ожидание, затем ошибка БД (её API отдаёт как 503)."""
    if IS_POSTGRES:
        pytest.skip("на PostgreSQL блокируются строки, а не вся база")
    with sessions() as holder, sessions() as waiter:
        lock_for_write(holder)
        waiter.connection().exec_driver_sql("PRAGMA busy_timeout=50")

        with pytest.raises(OperationalError, match="database is locked"):
            lock_for_write(waiter)

        holder.rollback()
        lock_for_write(waiter)  # освободилась — блокировка берётся
