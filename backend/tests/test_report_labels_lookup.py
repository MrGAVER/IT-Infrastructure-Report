"""lookup: запись справочника по необязательному внешнему ключу.

Внешние ключи вроде `support_method_id` необязательны (None), а справочники — словари с ключом-строкой: чтение `registry.get(None)` не
проходит проверку типов, хотя и безвредно. Запуск: pytest backend/tests/test_report_labels_lookup.py -v
"""

from __future__ import annotations

from app.reporting.labels import lookup


def test_lookup_returns_the_record_for_an_existing_key():
    record = object()
    assert lookup({"a": record}, "a") is record


def test_lookup_returns_none_for_a_missing_key_and_for_none():
    assert lookup({"a": object()}, "b") is None
    assert lookup({"a": object()}, None) is None
    assert lookup({}, None) is None
