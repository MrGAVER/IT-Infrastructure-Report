"""Регрессионные тесты замечаний кода-ревью ветки integration/single-instance-lock-and-ui-fixes-2026-11-28 (C-1, C-2, C-4).

Исходно были воспроизводящими (красными на коде ветки); после исправлений — постоянные тесты.
"""

from __future__ import annotations

import importlib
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
