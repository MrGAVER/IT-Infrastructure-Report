"""Тексты документации для тестов-стражей («в README описана такая-то настройка»).

Подробное описание вынесено из README в docs/*.md, поэтому проверки вида «документация упоминает X» читают весь корпус:
README.md и страницы docs/ первого уровня (без истории версий docs/changelog и архива docs/archive).
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def documentation_files() -> list[Path]:
    return [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]


@cache
def documentation_text() -> str:
    return "\n\n".join(path.read_text(encoding="utf-8") for path in documentation_files())
