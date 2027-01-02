"""Значения фильтров «колонка = значение»: строка из query-параметра → python-значение типа колонки.

Без приведения значение уходит в запрос строкой: на PostgreSQL сравнение boolean/integer с varchar — ошибка (500), а на SQLite
«flag = 'true'» или дата с опечаткой молча ничего не находят. Непригодное значение — 422 с именем поля, а не ошибка SQL.

Вид колонки и диапазон целых берутся из тех же правил, что проверяют тело POST/PUT (payload.column_rules), поэтому чтение и
запись не расходятся. Новый тип колонки — новый разборщик в _PARSERS, без правки ветвлений.

Пример: parse_filter_value(Rack, "height_u", "42")  # 42
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import DeclarativeBase

from ..timeutil import parse_iso_utc
from .payload import column_rules

_TRUE_TEXTS = frozenset({"1", "true", "yes"})
_FALSE_TEXTS = frozenset({"0", "false", "no"})
_SHOWN_VALUE_LIMIT = 80


def shorten_for_message(value: str) -> str:
    """Присланное значение для текста ошибки: длинное обрезается, чтобы ответ не повторял его целиком."""
    return value if len(value) <= _SHOWN_VALUE_LIMIT else value[:_SHOWN_VALUE_LIMIT] + "…"


def _reject(field: str, expected: str, value: str) -> HTTPException:
    return HTTPException(422, f"Поле {field}: ожидается {expected}, получено {shorten_for_message(value)!r}")


def _parse_bool(field: str, value: str, _: Any) -> bool:
    text = value.strip().lower()
    if text in _TRUE_TEXTS:
        return True
    if text in _FALSE_TEXTS:
        return False
    raise _reject(field, "true или false", value)


def _parse_int(field: str, value: str, bounds: tuple[int, int]) -> int:
    low, high = bounds
    try:
        number = int(value.strip())
    except ValueError:  # в том числе число длиннее предела int() для строк
        raise _reject(field, "целое число", value) from None
    if not low <= number <= high:
        raise _reject(field, f"целое число от {low} до {high}", value)
    return number


def _parse_date(field: str, value: str, _: Any) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise _reject(field, "дата ГГГГ-ММ-ДД", value) from None


def _parse_datetime(field: str, value: str, _: Any) -> datetime:
    """Время в БД — naive UTC, а API отдаёт его с «+00:00»: значение со смещением приводится к UTC, иначе драйвер SQLite
    смещение молча отбросил бы."""
    try:
        return parse_iso_utc(value.strip())
    except ValueError:
        raise _reject(field, "дата и время ISO 8601", value) from None


# Вид колонки (payload.column_rules) -> разборщик: (имя поля, значение, параметр правила). Строковые колонки разборщика не требуют.
_PARSERS: dict[str, Callable[[str, str, Any], Any]] = {
    "bool": _parse_bool,
    "int": _parse_int,
    "date": _parse_date,
    "datetime": _parse_datetime,
}


def parse_filter_value(model: type[DeclarativeBase], field: str, value: str) -> Any:
    """Значение фильтра в типе колонки `field` модели; HTTPException 422, если значение колонке не подходит."""
    kind, parameter = column_rules(model).get(field, ("str", None))
    parser = _PARSERS.get(kind)
    return value if parser is None else parser(field, value, parameter)
