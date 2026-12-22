"""Число одновременных формирований отчётов задаётся переменной INFRA_REGISTRY_REPORT_MAX_CONCURRENT (по умолчанию 2).

Раньше число слотов report_slot было константой в коде: на сервере с несколькими ядрами, где отчёты формируют несколько человек, его
нельзя было поднять без правки исходников. Предел защищает общий пул потоков, поэтому нижняя граница — 1, верхняя — 16: опечатка
(`1000`) не должна снимать защиту. Запуск: pytest backend/tests/test_report_max_concurrent_setting.py -v
"""

from __future__ import annotations

import importlib

import pytest
from app import config
from app.config import Settings
from app.services import report_limits

NAME = "INFRA_REGISTRY_REPORT_MAX_CONCURRENT"


def test_the_default_is_two():
    assert Settings.from_env({}).report_max_concurrent == 2
    assert Settings.from_env({NAME: ""}).report_max_concurrent == 2  # так docker-compose передаёт незаполненную переменную


@pytest.mark.parametrize(("raw", "expected"), [("1", 1), ("4", 4), (" 8 ", 8), ("16", 16)])
def test_a_valid_value_is_used(raw, expected):
    assert Settings.from_env({NAME: raw}).report_max_concurrent == expected


@pytest.mark.parametrize("raw", ["0", "-1", "17", "1000", "много", "2.5"])
def test_an_invalid_value_stops_the_startup_and_names_the_variable(raw):
    with pytest.raises(ValueError, match=NAME):
        Settings.from_env({NAME: raw})


def test_report_limits_takes_the_number_of_slots_from_the_settings(monkeypatch):
    monkeypatch.setattr(config, "settings", Settings.from_env({NAME: "3"}))
    reloaded = importlib.reload(report_limits)
    try:
        assert reloaded.REPORT_MAX_CONCURRENT == 3
        taken = [reloaded._REPORT_SLOTS.acquire(blocking=False) for _ in range(4)]
        assert taken == [True, True, True, False]
    finally:
        monkeypatch.undo()
        importlib.reload(report_limits)
    assert report_limits.REPORT_MAX_CONCURRENT == config.settings.report_max_concurrent
