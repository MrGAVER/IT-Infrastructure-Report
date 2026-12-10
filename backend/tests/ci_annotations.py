"""Упавшие тесты — в аннотации проверки GitHub Actions.

Лог задания открывается только в браузере под учётной записью GitHub, а вывод `pytest -rf` тонет в тысячах строк; из окружений без доступа
к логам (разработка с ИИ-помощником, автоматизация) причина красного CI вообще не видна: API отдаёт лишь «Process completed with exit
code 1». Аннотации `::error` видны и на странице PR, и через API проверки (`/check-runs/<id>/annotations`).

Хук подключается в conftest.py (`from ci_annotations import pytest_terminal_summary`), как хук бюджета пропусков из skip_budget.py, и
работает только в Actions (переменная GITHUB_ACTIONS=true): локальный вывод pytest не меняется. Сводка печатается в контроллере после
всех тестов, поэтому при pytest-xdist нет дублей, а команда `::error` всегда стоит в начале строки (иначе runner её не распознаёт).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

MAX_MESSAGE_LENGTH = 600
MAX_EVIDENCE_LINES = 3  # строки `E   …` из отчёта: тип исключения и сравнение значений; трассировка остаётся в логе


def _escape(text: str, *, as_property: bool = False) -> str:
    """Экранирование по правилам команд рабочего процесса: перевод строки и `%` всегда, `:` и `,` — в значениях свойств."""
    escaped = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return escaped.replace(":", "%3A").replace(",", "%2C") if as_property else escaped


def _evidence(report: Any) -> str:
    lines = [line.strip() for line in str(getattr(report, "longreprtext", "")).splitlines() if line.strip()]
    evidence = [line[1:].strip() for line in lines if line.startswith("E ")][:MAX_EVIDENCE_LINES]
    message = " | ".join(evidence) or (lines[-1] if lines else "причина не получена")
    return message[:MAX_MESSAGE_LENGTH]


def _location_properties(report: Any) -> str:
    """`file=…,line=…` — чтобы аннотация встала на строку теста в diff PR; путь считается от рабочего каталога runner."""
    workspace = os.environ.get("GITHUB_WORKSPACE")
    file_path = getattr(report, "fspath", None)
    if not workspace or not file_path:
        return ""
    try:
        relative = Path(file_path).resolve().relative_to(Path(workspace).resolve()).as_posix()
    except ValueError:
        return ""
    properties = f",file={_escape(relative, as_property=True)}"
    line = (getattr(report, "location", None) or (None, None))[1]
    return properties + (f",line={line + 1}" if isinstance(line, int) else "")


def github_error_annotation(report: Any) -> str:
    stage = {"setup": "ошибка подготовки (setup)", "teardown": "ошибка очистки (teardown)"}.get(getattr(report, "when", ""), "упал")
    title = _escape(f"Тест: {stage}", as_property=True)
    return f"::error title={title}{_location_properties(report)}::{_escape(f'{report.nodeid} — {_evidence(report)}')}"


def pytest_terminal_summary(terminalreporter: Any) -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    for kind in ("failed", "error"):
        for report in terminalreporter.stats.get(kind, []):
            terminalreporter.write_line(github_error_annotation(report))
