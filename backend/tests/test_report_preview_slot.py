"""Предпросмотр шаблона отчёта (`POST /report-builder/preview`) занимает тот же слот, что и формирование файла.

Предпросмотр материализует данные шаблона в памяти так же, как формирование отчёта (ограничено только число отданных строк), а
запустить его может роль viewer. Без слота цикл запросов предпросмотра занимал общий пул потоков, хотя сами отчёты уже ограничены
по параллелизму (report_limits.report_slot). Запуск: pytest backend/tests/test_report_preview_slot.py -v
"""

from __future__ import annotations

import ast
import threading
from pathlib import Path

import pytest
from app.services import report_limits
from app.services.report_limits import REPORT_MAX_CONCURRENT, REPORT_RETRY_AFTER_SECONDS

API = "/api/v1"
APP_DIR = Path(__file__).resolve().parent.parent / "app"
GRID_CONFIG = {
    "sheets": [
        {
            "title": "Лист1",
            "columns": [{"width": 25}],
            "rows": [
                {
                    "height": 18,
                    "repeat": True,
                    "data_source": {"root_entity": "information-systems"},
                    "cells": [{"col": 0, "kind": "field", "path": "name"}],
                }
            ],
        }
    ]
}
DOCX_CONFIG = {"blocks": [{"type": "heading", "text": "Заголовок"}]}


def _occupy_all_slots(monkeypatch) -> threading.BoundedSemaphore:
    slots = threading.BoundedSemaphore(REPORT_MAX_CONCURRENT)
    for _ in range(REPORT_MAX_CONCURRENT):
        assert slots.acquire(blocking=False)
    monkeypatch.setattr(report_limits, "_REPORT_SLOTS", slots)
    return slots


@pytest.mark.parametrize(("fmt", "config"), [("xlsx", GRID_CONFIG), ("docx", DOCX_CONFIG)])
def test_preview_is_rejected_with_503_when_every_slot_is_busy(client, monkeypatch, fmt, config):
    _occupy_all_slots(monkeypatch)
    response = client.post(f"{API}/report-builder/preview", json={"format": fmt, "config": config})
    assert response.status_code == 503, response.text
    assert response.headers["Retry-After"] == str(REPORT_RETRY_AFTER_SECONDS)


def test_preview_works_again_once_a_slot_is_free(client, monkeypatch):
    slots = _occupy_all_slots(monkeypatch)
    assert client.post(f"{API}/report-builder/preview", json={"format": "xlsx", "config": GRID_CONFIG}).status_code == 503
    slots.release()
    response = client.post(f"{API}/report-builder/preview", json={"format": "xlsx", "config": GRID_CONFIG})
    assert response.status_code == 200, response.text


def test_the_slot_is_released_after_a_template_error(client):
    """Ошибка шаблона (422) не оставляет слот занятым: иначе после `REPORT_MAX_CONCURRENT` таких запросов API отвечало бы 503 всегда."""
    bad = {"sheets": [{"title": "Лист1", "columns": [{"width": 25}], "rows": [{"height": 18, "cells": [{"col": 5, "kind": "static"}]}]}]}
    for _ in range(REPORT_MAX_CONCURRENT + 2):
        assert client.post(f"{API}/report-builder/preview", json={"format": "xlsx", "config": bad}).status_code == 422
    assert client.post(f"{API}/report-builder/preview", json={"format": "xlsx", "config": GRID_CONFIG}).status_code == 200


def test_contract_every_preview_call_is_inside_the_slot():
    """Новый эндпоинт, собирающий данные шаблона без слота, ломает этот тест, а не пул потоков."""
    heavy = {"preview_grid", "preview_rows"}

    def calls_outside_slot(path: Path) -> list[int]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

        def in_slot(node: ast.AST) -> bool:
            while node in parents:
                node = parents[node]
                if isinstance(node, ast.With) and any(
                    isinstance(item.context_expr, ast.Call) and getattr(item.context_expr.func, "id", "") == "report_slot"
                    for item in node.items
                ):
                    return True
            return False

        return [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in heavy and not in_slot(node)
        ]

    offenders = {str(path.relative_to(APP_DIR)): lines for path in (APP_DIR / "api").glob("*.py") if (lines := calls_outside_slot(path))}
    assert offenders == {}
