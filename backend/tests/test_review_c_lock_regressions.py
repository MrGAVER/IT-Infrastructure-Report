"""Регрессионные тесты замечаний кода-ревью ветки integration/single-instance-lock-and-ui-fixes-2026-11-28 (C-1, C-2, C-4).

Исходно были воспроизводящими (красными на коде ветки); после исправлений — постоянные тесты.
"""

from __future__ import annotations

import ctypes
import functools
import importlib
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

from app.services import instance_lock
from app.services.instance_lock import InstanceLock, LockTiming

REPO_ROOT = Path(__file__).resolve().parents[2]
FAST = LockTiming(heartbeat_interval=0.05, self_fence_after=0.2, stale_after=0.6, poll_interval=0.02, busy_timeout=2.0)


@pytest.fixture()
def launcher(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO_ROOT))
    sys.modules.pop("launcher", None)
    module = importlib.import_module("launcher")
    yield module
    sys.modules.pop("launcher", None)


def test_c1_owner_stops_before_a_challenger_takes_over_even_if_one_heartbeat_call_hangs(tmp_path):
    """Инвариант модуля: «владелец отключается раньше, чем претендент решит, что владельца нет».

    Вызов записи пульса к недоступной сетевой папке может зависнуть надолго: busy_timeout SQLite ограничивает только ожидание
    блокировки, но не зависший ввод-вывод. Проверка «пульса нет дольше self_fence_after» выполняется только ПОСЛЕ возврата такого
    вызова, поэтому владелец останавливается позже, чем претендент (через stale_after) заберёт аренду.
    """
    lock_file = tmp_path / "infra_registry.db.instance-lock"
    stopped_at: list[float] = []
    owner = InstanceLock(
        lock_file,
        host="PC-A",
        pid=100,
        timing=FAST,
        process_probe=lambda _pid: True,
        on_lost=lambda _reason: stopped_at.append(time.monotonic()),
    )
    owner.acquire()
    hang = threading.Event()

    def hanging_beat():
        hang.wait(2.0)  # «зависший» вызов к пропавшей сетевой папке
        return instance_lock._Beat.FAILED

    owner._beat = hanging_beat
    challenger = InstanceLock(lock_file, host="PC-B", pid=200, timing=FAST, process_probe=lambda _pid: True)
    try:
        challenger.acquire()  # владелец молчит дольше stale_after — претендент забирает аренду
        took_over_at = time.monotonic()
        deadline = time.monotonic() + 4
        while not stopped_at and time.monotonic() < deadline:
            time.sleep(0.01)
        assert stopped_at, "владелец так и не остановился"
        late = stopped_at[0] - took_over_at
        assert late <= 0, f"владелец остановился на {late:.2f} с ПОЗЖЕ, чем претендент взял аренду: оба считали себя владельцами"
    finally:
        hang.set()
        challenger.release()
        owner.release()


def test_c1_force_exit_happens_before_a_challenger_may_take_over(launcher):
    """Остаточный риск C-1: после объявления потери сервер ещё останавливается штатно. Этот срок вместе с самоотключением владельца
    (self_fence_after + шаг сторожа) обязан уложиться в stale_after — до него претендент аренду не забирает."""
    timing = LockTiming()
    step = min(timing.heartbeat_interval, timing.self_fence_after) / 2
    assert timing.self_fence_after + step + launcher.LOCK_LOST_FORCE_EXIT_SECONDS < timing.stale_after


def test_c2_force_exit_watchdog_does_not_kill_the_process_after_a_clean_stop(launcher, monkeypatch):
    """После штатной остановки сервера serve() вызывает fail(): в EXE она ждёт Enter, чтобы текст успели прочитать.

    Но принудительный выход, взведённый в stop_after_lock_loss, никто не отменяет — через force_exit_after секунд процесс
    завершается os._exit(3) прямо во время чтения сообщения (окно консоли закрывается вместе с процессом).
    """
    import uvicorn

    forced: list[int] = []

    class FakeServer:
        should_exit = False

        def __init__(self, config):
            pass

        def run(self):
            handler["callback"]("потеряна")  # владение потеряно; сервер остановился штатно сразу же (run() вернулся)

    class FakeLock:
        lost = True
        lost_reason = "Блокировка потеряна."

        def set_on_lost(self, callback):
            handler["callback"] = callback

    handler: dict = {}
    monkeypatch.setattr(uvicorn, "Config", lambda *args, **kwargs: object())
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setattr(
        launcher, "stop_after_lock_loss", functools.partial(launcher.stop_after_lock_loss, force_exit_after=0.2, exit_func=forced.append)
    )

    def fail_waiting_for_enter(message, code=2):
        time.sleep(0.8)  # человек читает сообщение, окно ждёт Enter
        raise SystemExit(code)

    monkeypatch.setattr(launcher, "fail", fail_waiting_for_enter)
    with pytest.raises(SystemExit):
        launcher.serve(object(), type("S", (), {"listen_host": "127.0.0.1"})(), 8000, FakeLock())
    assert forced == [], f"процесс принудительно завершён (код {forced}) уже после штатной остановки сервера, пока открыто окно с ошибкой"


def test_c2_lock_loss_exits_with_the_same_code_after_a_clean_stop_and_after_a_forced_one(launcher, monkeypatch):
    """Код выхода при потере блокировки один и тот же: и когда сервер остановился штатно, и когда пришлось завершать принудительно."""
    import uvicorn

    handler: dict = {}

    class FakeServer:
        should_exit = False

        def __init__(self, config):
            pass

        def run(self):
            handler["callback"]("потеряна")

    class FakeLock:
        lost = True
        lost_reason = "Блокировка потеряна."

        def set_on_lost(self, callback):
            handler["callback"] = callback

    monkeypatch.setattr(uvicorn, "Config", lambda *args, **kwargs: object())
    monkeypatch.setattr(uvicorn, "Server", FakeServer)
    monkeypatch.setattr(
        launcher, "stop_after_lock_loss", functools.partial(launcher.stop_after_lock_loss, force_exit_after=30, exit_func=lambda code: None)
    )
    with pytest.raises(SystemExit) as clean_stop:
        launcher.serve(object(), type("S", (), {"listen_host": "127.0.0.1"})(), 8000, FakeLock())

    forced: list[int] = []
    timer = launcher.stop_after_lock_loss(
        type("Srv", (), {"should_exit": False})(), "причина", force_exit_after=0.01, exit_func=forced.append
    )
    timer.join(timeout=2)
    assert clean_stop.value.code == launcher.EXIT_CODE_LOCK_LOST
    assert forced == [launcher.EXIT_CODE_LOCK_LOST]


def test_c2_stop_after_lock_loss_returns_the_timer_so_that_it_can_be_cancelled(launcher):
    forced: list[int] = []
    server = type("Srv", (), {"should_exit": False})()
    timer = launcher.stop_after_lock_loss(server, "причина", force_exit_after=0.3, exit_func=forced.append)
    assert server.should_exit is True
    timer.cancel()
    time.sleep(0.5)
    assert forced == [], "отменённый таймер всё равно сработал"


@pytest.mark.parametrize(
    "last_error", [0, 1, 31, 1450]
)  # неизвестные ошибки OpenProcess, НЕ «неверный параметр» (87) и НЕ «нет доступа» (5)
def test_c4_unknown_openprocess_error_is_treated_as_process_exists(monkeypatch, last_error):
    """Принцип модуля (docstring process_exists): сомнение трактуется как «процесс есть» — ошибка ведёт к отказу запуска, а не к захвату.

    Сейчас _windows_process_exists возвращает «нет такого процесса» при ЛЮБОЙ ошибке OpenProcess, кроме ERROR_ACCESS_DENIED, —
    и претендент забирает аренду немедленно, не дожидаясь stale_after.
    """

    class FakeKernel32:
        OpenProcess = staticmethod(lambda *args: 0)  # дескриптор не получен
        GetExitCodeProcess = staticmethod(lambda *args: 1)
        CloseHandle = staticmethod(lambda *args: 1)

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: FakeKernel32, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: last_error, raising=False)
    monkeypatch.setattr(os, "kill", lambda *args: pytest.fail("os.kill на Windows завершил бы чужой процесс"))
    assert instance_lock.process_exists(4242) is True


def _lock_failure_message(launcher, monkeypatch, make_error) -> str:
    """Текст, с которым запуск отказывается из-за сбоя файла блокировки (fail подменён: возвращает сообщение вместо выхода)."""

    class FailingLock:
        path = Path("/data/infra_registry.lock")

        def __init__(self, *args, **kwargs):
            pass

        def acquire(self):
            raise make_error()

    monkeypatch.setattr(instance_lock, "InstanceLock", FailingLock)
    monkeypatch.delenv(instance_lock.SKIP_LOCK_ENV, raising=False)
    messages: list[str] = []

    def fail(message, code=2):
        messages.append(message)
        raise SystemExit(code)

    monkeypatch.setattr(launcher, "fail", fail)
    with pytest.raises(SystemExit):
        launcher.acquire_instance_lock(Path("/data/infra_registry.db"), 8000)
    return messages[0]


def _lock_error(cause: Exception | None, text: str = "Не удалось работать с файлом блокировки"):
    error = instance_lock.InstanceLockError(f"{text}: {cause}" if cause else text)
    error.__cause__ = cause
    return error


def test_c8_a_permission_problem_gets_the_permission_advice_and_not_the_delete_advice(launcher, monkeypatch):
    message = _lock_failure_message(launcher, monkeypatch, lambda: _lock_error(sqlite3.OperationalError("unable to open database file")))

    assert "права на каталог данных" in message and "сетевой папки" in message
    assert "удалите файл" not in message, "удаление файла при проблеме с правами не поможет"
    assert message.index("права на каталог") < message.index(instance_lock.SKIP_LOCK_ENV), "обход — после совета по причине"
    assert "опасно" in message
    assert "Traceback" not in message


def test_c8_a_read_only_directory_is_a_permission_problem_too(launcher, monkeypatch):
    message = _lock_failure_message(
        launcher, monkeypatch, lambda: _lock_error(sqlite3.OperationalError("attempt to write a readonly database"))
    )

    assert "права на каталог данных" in message and "удалите файл" not in message


def test_c8_a_busy_lock_file_asks_to_retry_instead_of_deleting_it(launcher, monkeypatch):
    message = _lock_failure_message(launcher, monkeypatch, lambda: _lock_error(sqlite3.OperationalError("database is locked")))

    assert "Повторите запуск" in message and "удалите файл" not in message


@pytest.mark.parametrize(
    "make_error",
    [
        lambda: _lock_error(None, "Не удалось захватить блокировку: запись о владельце постоянно меняется"),
        lambda: _lock_error(sqlite3.DatabaseError("file is not a database")),
    ],
    ids=["record_keeps_changing", "broken_content"],
)
def test_c8_a_changing_record_or_broken_content_keeps_the_delete_advice_and_warns_about_the_bypass(launcher, monkeypatch, make_error):
    message = _lock_failure_message(launcher, monkeypatch, make_error)

    assert "удалите файл /data/infra_registry.lock" in message.replace("\\", "/")
    assert message.index("удалите файл") < message.index(instance_lock.SKIP_LOCK_ENV), (
        "совет про переменную окружения — после совета про файл"
    )
    assert "опасно" in message
