"""Операторы фильтра строк отчёта описаны одной таблицей предикатов; docx- и xlsx-валидаторы проверяют имя оператора по ней же.

Раньше `_matches_filters` была цепочкой из семи `if op == ...`, а набор допустимых имён лежал в двух модулях (report_engine и report_grid)
отдельными копиями: оператор, добавленный в одном месте, валидатор другого формата отвергал. Запуск:
pytest backend/tests/test_report_filter_operators.py -v
"""

from __future__ import annotations

import pytest
from app.services import report_engine, report_grid
from app.services.report_engine import FILTER_PREDICATES

OPERATORS = ["eq", "ne", "contains", "not_contains", "not_empty", "is_true", "is_false"]


def test_the_table_lists_exactly_the_documented_operators():
    assert set(FILTER_PREDICATES) == set(OPERATORS)


def test_both_validators_use_the_one_set_of_names():
    assert report_engine._FILTER_OPS is report_grid._FILTER_OPS
    assert report_engine._FILTER_OPS == frozenset(FILTER_PREDICATES)


@pytest.mark.parametrize(
    ("op", "text", "value", "expected"),
    [
        ("eq", "abc", "abc", True),
        ("eq", "abc", "abd", False),
        ("ne", "abc", "abd", True),
        ("ne", "abc", "abc", False),
        ("contains", "abcdef", "cde", True),
        ("contains", "abc", "x", False),
        ("not_contains", "abc", "x", True),
        ("not_contains", "abcdef", "cde", False),
        ("not_empty", "x", "", True),
        ("not_empty", "", "", False),
        ("is_true", "да", "", True),
        ("is_true", "нет", "", False),
        ("is_true", "", "", False),
        ("is_false", "нет", "", True),
        ("is_false", "", "", True),
        ("is_false", "да", "", False),
    ],
)
def test_every_predicate(op, text, value, expected):
    assert FILTER_PREDICATES[op](text, value) is expected
