"""Регрессионные тесты замечаний кода-ревью ветки integration/single-instance-lock-and-ui-fixes-2026-11-28 к плановым копиям базы (B-*).

Исходно воспроизводящие (красные на коде ветки); после исправлений — постоянные тесты. Основные тесты копий — test_review_p3_scheduled_backup.py.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from pathlib import Path

import pytest

from app.services import backup_scheduler, db_backup
from app.services.db_backup import auto_backup_time, backup_scheduled, latest_auto_backup
from test_review_p3_backup_settings import URL, sqlite_setup  # noqa: F401  (фикстура настроек копий: файловая SQLite и каталог копий)

STRAY_NAME = "infra_registry.auto.99999999-999999.bak"  # подходит под маску «8 цифр, дефис, 6 цифр», но датой не является


def _make_database(path: Path, rows: int = 3) -> Path:
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE IF NOT EXISTS devices (id INTEGER PRIMARY KEY, name TEXT)")
        connection.executemany("INSERT INTO devices (name) VALUES (?)", [(f"srv-{i}",) for i in range(rows)])
    connection.close()
    return path


@pytest.fixture()
def database(tmp_path) -> Path:
    return _make_database(tmp_path / "infra_registry.db")


@pytest.fixture()
def backup_dir(tmp_path) -> Path:
    directory = tmp_path / "backups"
    directory.mkdir()
    return directory


@pytest.fixture()
def distinct_timestamps(monkeypatch):
    """Имя копии содержит секунды: две копии за одну секунду получили бы одно имя."""
    counter = iter(range(1, 1000))
    monkeypatch.setattr(db_backup, "_timestamp", lambda: f"20261124-{next(counter):06d}")


def _run_scheduler(monkeypatch, db_path: Path, backup_dir: Path, *, interval_hours: float = 24, copy_result=None):
    """Прогон планировщика без реального ожидания: возвращает (паузы, итоги попыток, задача)."""
    delays: list[float] = []
    attempts: list[backup_scheduler.BackupAttempt] = []
    real_sleep = asyncio.sleep

    async def scenario():
        finished = asyncio.Event()

        async def fake_sleep(delay):
            delays.append(delay)
            if len(delays) >= 2:  # пауза до первой копии и ещё одна после неё
                finished.set()
                await real_sleep(3600)
            await real_sleep(0)

        monkeypatch.setattr(backup_scheduler.asyncio, "sleep", fake_sleep)
        monkeypatch.setattr(backup_scheduler, "backup_scheduled", lambda *args: copy_result)
        task = asyncio.create_task(backup_scheduler.run_scheduled_backups(db_path, backup_dir, interval_hours, 7, attempts.append))
        # Ждём либо нужного числа пауз, либо смерти задачи (дефект: планировщик молча завершается) — иначе красный тест завис бы навсегда.
        waiter = asyncio.ensure_future(finished.wait())
        await asyncio.wait({waiter, task}, timeout=10, return_when=asyncio.FIRST_COMPLETED)
        waiter.cancel()
        await backup_scheduler.stop_backup_scheduler(task)
        return task

    task = asyncio.run(scenario())
    return delays, attempts, task


# --- B-1: имя копии с невозможной датой ------------------------------------------------------------------------------------------------


def test_b1_a_name_that_is_not_a_date_is_not_a_scheduled_backup(database, backup_dir):
    stray = backup_dir / STRAY_NAME
    stray.write_bytes(b"x")

    assert auto_backup_time(stray) is None
    assert latest_auto_backup(database, backup_dir) is None, "посторонний файл не считается плановой копией"
    assert backup_scheduler.seconds_until_due(database, backup_dir, 24 * 3600) == 0, "копий нет — пора делать"


def test_b1_rotation_neither_deletes_a_stray_file_nor_lets_it_displace_real_copies(database, backup_dir, distinct_timestamps):
    stray = backup_dir / STRAY_NAME
    stray.write_bytes(b"x")
    keep = 3
    made = []
    for _ in range(keep + 1):
        later = time.time() + 10 * (len(made) + 1)
        os.utime(database, (later, later))  # база «изменилась» — следующая копия нужна
        made.append(backup_scheduled(database, backup_dir, keep=keep))

    remaining = sorted(p.name for p in backup_dir.iterdir())
    assert stray.name in remaining, "чужой файл ротация не трогает"
    real = [name for name in remaining if name != stray.name]
    assert real == sorted(m.name for m in made[-keep:]), "настоящих копий осталось ровно keep, самые новые"


def test_b1_scheduler_survives_an_unreadable_directory_and_retries(monkeypatch, database, backup_dir):
    """Каталог копий нечитаем на первом шаге цикла (отключён сетевой диск): задача не умирает, ошибка видна в итоге попытки, повтор — через час.
    Подмена вместо chmod 000: работает и на Windows, и от root."""
    calls = {"n": 0}
    real_matching = db_backup._matching_backups

    def flaky(directory, pattern):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("сетевой диск отключён")
        return real_matching(directory, pattern)

    monkeypatch.setattr(db_backup, "_matching_backups", flaky)
    delays, attempts, task = _run_scheduler(monkeypatch, database, backup_dir)

    assert task.cancelled(), "планировщик жив до отмены, а не завершился сам"
    assert delays[0] == backup_scheduler.RETRY_AFTER_FAILURE_SECONDS
    assert attempts and attempts[0].ok is False and "сетевой диск отключён" in attempts[0].error


def test_b1_scheduler_survives_a_stray_file_with_an_impossible_date(monkeypatch, database, backup_dir):
    (backup_dir / STRAY_NAME).write_bytes(b"x")
    delays, attempts, task = _run_scheduler(monkeypatch, database, backup_dir)

    assert task.cancelled()
    assert delays[0] == 0, "настоящих копий нет — первая копия сразу"


def test_b1_settings_page_is_200_with_a_stray_file_in_the_backup_directory(client, sqlite_setup):  # noqa: F811
    backups = sqlite_setup["backups"]
    backups.mkdir(parents=True, exist_ok=True)
    (backups / STRAY_NAME).write_bytes(b"x")

    response = client.get(URL)

    assert response.status_code == 200, response.text
    assert response.json()["latest"] is None
