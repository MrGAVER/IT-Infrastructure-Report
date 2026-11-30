"""Регрессионные тесты замечаний кода-ревью ветки integration/single-instance-lock-and-ui-fixes-2026-11-28 к плановым копиям базы (B-*).

Исходно воспроизводящие (красные на коде ветки); после исправлений — постоянные тесты.
Основные тесты копий — test_review_p3_scheduled_backup.py.
"""

from __future__ import annotations

import asyncio
import calendar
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
    monkeypatch.setattr(db_backup, "_utc_timestamp", lambda: f"20261124-{next(counter):06d}")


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
    """Каталог копий нечитаем на первом шаге цикла (отключён сетевой диск): задача не умирает, ошибка видна в итоге попытки,
    повтор — через час.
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


# --- B-4: сбой ротации после успешной копии ---------------------------------------------------------------------------------------------


def _age(path: Path, seconds: float) -> None:
    moment = time.time() - seconds
    os.utime(path, (moment, moment))


def test_b4_rotation_failure_does_not_turn_a_successful_copy_into_an_error(database, backup_dir, monkeypatch, caplog):
    """Копия создана и проверена — ошибка ротации (антивирус держит старый файл, файл исчез между iterdir и stat)
    не делает её «не созданной»."""

    def broken_rotation(*args):
        raise PermissionError("файл занят антивирусом")

    monkeypatch.setattr(db_backup, "_rotate_auto_backups", broken_rotation)
    with caplog.at_level("WARNING"):
        backup = backup_scheduled(database, backup_dir)

    assert backup is not None and backup.is_file(), "копия возвращена"
    assert "старые копии убрать не удалось" in caplog.text


def test_b4_one_locked_old_copy_does_not_stop_the_cleanup_of_the_others(database, backup_dir, distinct_timestamps, monkeypatch):
    for number in range(1, 5):
        old_copy = backup_dir / f"infra_registry.auto.20260101-{number:06d}.bak"
        old_copy.write_bytes(b"x")
        _age(old_copy, 7200)  # база новее последней копии — копия нужна
    locked = backup_dir / "infra_registry.auto.20260101-000002.bak"
    real_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        if self == locked:
            raise PermissionError("файл занят")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    backup = backup_scheduled(database, backup_dir, keep=1)

    assert backup is not None
    names = sorted(p.name for p in backup_dir.iterdir())
    assert locked.name in names, "занятый файл остался"
    assert "infra_registry.auto.20260101-000001.bak" not in names and "infra_registry.auto.20260101-000003.bak" not in names, (
        "остальные убраны"
    )


def test_b4_a_stale_temporary_file_is_removed_by_the_next_rotation(database, backup_dir):
    stale = backup_dir / "infra_registry.auto.20260101-000001.bak.tmp"
    fresh = backup_dir / "infra_registry.auto.20260101-000002.bak.tmp"
    for leftover in (stale, fresh):
        leftover.write_bytes(b"x")
    _age(stale, 2 * 3600)

    backup_scheduled(database, backup_dir)

    assert not stale.exists(), "брошенный временный файл убирается"
    assert fresh.exists(), "свежий может быть чужой работающей копией"


def test_b4_stale_temporary_files_of_pre_migration_copies_are_cleaned_too(tmp_path):
    """Временные файлы копий перед миграцией (`.pre-….bak.tmp`) при обрыве процесса раньше нигде не чистились."""
    database = _make_database(tmp_path / "infra_registry.db")
    stale = tmp_path / "infra_registry.pre-3a7c1e5d.20260101-000001.bak.tmp"
    stranger = tmp_path / "other.pre-3a7c1e5d.20260101-000001.bak.tmp"
    for leftover in (stale, stranger):
        leftover.write_bytes(b"x")
    _age(stale, 2 * 3600)
    _age(stranger, 2 * 3600)

    db_backup._rotate_backups(database)

    assert not stale.exists()
    assert stranger.exists(), "чужие файлы рядом с базой не трогаем"


# --- B-5: права копий ---------------------------------------------------------------------------------------------------------------


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def test_b5_pre_migration_copy_is_private_like_the_scheduled_one(tmp_path):
    """В копиях — хэши паролей и весь журнал аудита: копия перед миграцией не может быть открытее плановой."""
    database = _make_database(tmp_path / "infra_registry.db")  # есть данные, но нет alembic_version — значит, нужна копия перед миграцией
    previous_umask = os.umask(0o022)
    try:
        backup = db_backup.backup_before_migration(database, db_backup._alembic_config())
    finally:
        os.umask(previous_umask)

    assert backup is not None and backup.is_file()
    if os.name == "posix":
        assert _mode(backup) == 0o600


class _SpyConnection:
    """Обёртка над соединением SQLite: перед backup() записывает, существует ли файл-приёмник и какие у него права."""

    def __init__(self, real: sqlite3.Connection, path: Path, log: list[tuple[Path, int | None]]):
        self._real, self._path, self._log = real, path, log

    def backup(self, target, **kwargs):
        destination = target._path if isinstance(target, _SpyConnection) else None
        if destination is not None:
            self._log.append((destination, _mode(destination) if destination.exists() else None))
        return self._real.backup(target._real if isinstance(target, _SpyConnection) else target, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.mark.parametrize("kind", ["scheduled", "pre_migration"])
def test_b5_a_temporary_copy_is_never_wider_than_0600_while_data_is_being_written(tmp_path, monkeypatch, kind):
    """Приватным должен быть уже временный файл — до записи в него данных, а не после (иначе хэши паролей какое-то время читаемы)."""
    database = _make_database(tmp_path / "infra_registry.db")
    log: list[tuple[Path, int | None]] = []
    real_connect = sqlite3.connect
    monkeypatch.setattr(db_backup.sqlite3, "connect", lambda path, *a, **kw: _SpyConnection(real_connect(path, *a, **kw), Path(path), log))
    previous_umask = os.umask(0o022)
    try:
        if kind == "scheduled":
            existing_wide = tmp_path / "backups"
            existing_wide.mkdir(mode=0o755)  # каталог уже существует с широкими правами: mkdir(mode=0o700, exist_ok=True) их не сужает
            backup_scheduled(database, existing_wide)
        else:
            db_backup.backup_before_migration(database, db_backup._alembic_config())
    finally:
        os.umask(previous_umask)

    assert log, "запись копии не перехвачена"
    for destination, mode in log:
        assert mode is not None, f"к началу записи временного файла {destination.name} ещё нет: права выставляются позже данных"
        if os.name == "posix":
            assert mode & 0o077 == 0, f"временный файл {destination.name} при записи имел права {oct(mode)}"


# --- B-2: плановая копия не блокирует запись приложения на время копирования -------------------------------------------------------


class _BackupSpy:
    """Подмена sqlite3.connect: перехватывает вызовы Connection.backup (у встроенного типа метод не подменить)."""

    calls: list[dict]

    def __init__(self, real: sqlite3.Connection, behaviour=None):
        self._real, self._behaviour = real, behaviour

    def backup(self, target, **kwargs):
        _BackupSpy.calls.append(kwargs)
        if self._behaviour is not None:
            return self._behaviour(self._real, target, kwargs)
        return self._real.backup(target._real if isinstance(target, _BackupSpy) else target, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


def _spy_on_backup(monkeypatch, behaviour=None) -> list[dict]:
    _BackupSpy.calls = []
    real_connect = sqlite3.connect
    monkeypatch.setattr(db_backup.sqlite3, "connect", lambda path, *a, **kw: _BackupSpy(real_connect(path, *a, **kw), behaviour))
    return _BackupSpy.calls


def test_b2_scheduled_backup_copies_in_steps_so_that_writers_are_not_blocked(database, backup_dir, monkeypatch):
    """Страж: одношаговый backup (pages=-1) держит блокировку чтения источника всю копию — любая запись приложения ждала бы её конца."""
    calls = _spy_on_backup(monkeypatch)

    backup_scheduled(database, backup_dir)

    assert len(calls) == 1
    assert calls[0]["pages"] == db_backup.BACKUP_PAGES_PER_STEP > 0
    assert calls[0]["sleep"] == db_backup.BACKUP_STEP_SLEEP_SECONDS > 0


def test_b2_a_stepwise_copy_of_a_multi_step_database_is_whole_and_consistent(tmp_path, backup_dir, monkeypatch):
    """База из нескольких шагов копирования: копия проходит quick_check и содержит все строки, бывшие на момент начала."""
    database = tmp_path / "infra_registry.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE blobs (id INTEGER PRIMARY KEY, payload BLOB)")
        connection.executemany(
            "INSERT INTO blobs (payload) VALUES (?)", [(os.urandom(2000),) for _ in range(3000)]
        )  # ≈ 6 МБ — несколько шагов
    connection.close()
    monkeypatch.setattr(db_backup, "BACKUP_PAGES_PER_STEP", 16)  # шагов заведомо много
    calls = _spy_on_backup(monkeypatch)

    backup = backup_scheduled(database, backup_dir)

    assert backup is not None and calls[0]["pages"] == 16
    monkeypatch.undo()  # дальше нужен настоящий sqlite3.connect (подмена действует на весь модуль sqlite3)
    with sqlite3.connect(backup) as copy:
        assert copy.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert copy.execute("SELECT COUNT(*) FROM blobs").fetchone() == (3000,)
    assert sorted(p.name for p in backup_dir.iterdir()) == [backup.name], "временного файла не осталось"


def test_b2_a_database_that_keeps_changing_does_not_hold_the_backup_forever(database, backup_dir, monkeypatch):
    """Источник меняют другим соединением — SQLite перезапускает копирование с начала.
    Общее время ограничено: ScheduledBackupError, без файла."""
    monkeypatch.setattr(db_backup, "BACKUP_MAX_SECONDS", 0.05)

    def never_finishes(real, target, kwargs):
        while True:  # каждый «шаг» заканчивается сообщением о ходе, а работа так и не подходит к концу
            time.sleep(0.01)
            kwargs["progress"](0, 500, 1000)

    _spy_on_backup(monkeypatch, never_finishes)

    with pytest.raises(db_backup.ScheduledBackupError, match="слишком активно"):
        backup_scheduled(database, backup_dir)

    assert list(backup_dir.iterdir()) == [], "ни копии, ни временного файла"


# --- B-6: метка времени в имени плановой копии — UTC -----------------------------------------------------------------------------------


def _set_timezone(monkeypatch, name: str) -> None:
    """Часовой пояс процесса. На Windows tzset нет — там тест проверяет то же без подмены (метка в UTC не зависит от пояса)."""
    monkeypatch.setenv("TZ", name)
    if hasattr(time, "tzset"):
        time.tzset()


@pytest.fixture()
def restore_timezone(monkeypatch):
    yield
    monkeypatch.undo()
    if hasattr(time, "tzset"):
        time.tzset()


def _stamp(backup: Path) -> str:
    return backup.name.split(".")[-2]


def test_b6_scheduled_copy_name_uses_utc(database, backup_dir, monkeypatch, restore_timezone):
    """В часовом поясе UTC+14 (Pacific/Kiritimati) локальная метка отличалась бы от UTC на 14 часов."""
    _set_timezone(monkeypatch, "Pacific/Kiritimati")
    before = calendar.timegm(time.gmtime())

    backup = backup_scheduled(database, backup_dir)

    after = calendar.timegm(time.gmtime())
    assert backup is not None
    stamped = calendar.timegm(time.strptime(_stamp(backup), "%Y%m%d-%H%M%S"))
    assert before - 1 <= stamped <= after + 1, f"метка {_stamp(backup)} не равна текущему времени UTC"


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "America/Los_Angeles", "UTC", "Asia/Kolkata"])
def test_b6_the_backup_time_does_not_depend_on_the_time_zone(monkeypatch, restore_timezone, zone):
    _set_timezone(monkeypatch, zone)
    path = Path("infra_registry.auto.20261124-120000.bak")

    assert auto_backup_time(path) == calendar.timegm((2026, 11, 24, 12, 0, 0))


def test_b6_the_due_time_does_not_depend_on_the_time_zone(database, backup_dir, monkeypatch, restore_timezone):
    taken = calendar.timegm(time.gmtime()) - 3600  # копия сделана час назад по UTC
    (backup_dir / f"infra_registry.auto.{time.strftime('%Y%m%d-%H%M%S', time.gmtime(taken))}.bak").write_bytes(b"x")
    delays = []
    for zone in ("Pacific/Kiritimati", "America/Los_Angeles", "UTC"):
        _set_timezone(monkeypatch, zone)
        delays.append(backup_scheduler.seconds_until_due(database, backup_dir, 24 * 3600))

    assert max(delays) - min(delays) < 5, f"срок следующей копии зависит от пояса: {delays}"
    assert abs(delays[0] - 23 * 3600) < 5, "интервал считается от настоящего момента копии (час назад)"


def test_b6_copies_made_after_a_time_zone_change_get_increasing_names(database, backup_dir, monkeypatch, restore_timezone):
    """Ноутбук в командировке: пояс сменился, а метки копий по-прежнему возрастают (по локальному времени «после» оказалось бы «раньше»)."""
    names = []
    for zone, later in (("Pacific/Kiritimati", 10), ("America/Los_Angeles", 20)):
        _set_timezone(monkeypatch, zone)
        moment = time.time() + later
        os.utime(database, (moment, moment))  # база изменилась — следующая копия нужна
        monkeypatch.setattr(
            db_backup, "_utc_timestamp", lambda later=later: time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() + later))
        )
        names.append(backup_scheduled(database, backup_dir).name)

    assert names == sorted(names) and names[0] != names[1]
    assert [auto_backup_time(backup_dir / name) for name in names] == sorted(auto_backup_time(backup_dir / name) for name in names)


def test_b6_the_pre_migration_copy_name_is_not_changed(tmp_path):
    """Формат копии перед миграцией (`.pre-…`) остаётся прежним — решение владельца."""
    database = _make_database(tmp_path / "infra_registry.db")

    backup = db_backup.backup_before_migration(database, db_backup._alembic_config())

    assert backup is not None and ".pre-" in backup.name and db_backup._backup_pattern(database).match(backup.name)
