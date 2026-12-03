"""Код-ревью main 2026-12-02, п. 2: формирование отчётов ограничено по параллелизму, а квоты корня и audit/ раздельные.

Эндпоинты формирования синхронные и работают в общем пуле потоков (~40); отчёт строится из почти всего реестра в памяти.
Без предела пара десятков параллельных запросов от роли viewer занимала пул, и API переставало отвечать, включая вход.
Лишний запрос теперь сразу получает 503 с Retry-After (как тяжёлый экспорт диаграмм и проверка паролей).

Запуск: pytest backend/tests/test_report_limits.py -v
"""

from __future__ import annotations

import ast
import threading
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services import report_cleanup, report_limits
from app.services.report_limits import REPORT_MAX_CONCURRENT, REPORT_RETRY_AFTER_SECONDS, report_slot

API = "/api/v1"
APP_DIR = Path(__file__).resolve().parent.parent / "app"


@pytest.fixture()
def report_dir(tmp_path, monkeypatch):
    from app.api import report_builder, reports

    monkeypatch.setattr(reports, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(report_builder, "REPORT_DIR", tmp_path)
    return tmp_path


def _occupy_all_slots(monkeypatch) -> threading.BoundedSemaphore:
    slots = threading.BoundedSemaphore(REPORT_MAX_CONCURRENT)
    for _ in range(REPORT_MAX_CONCURRENT):
        assert slots.acquire(blocking=False)
    monkeypatch.setattr(report_limits, "_REPORT_SLOTS", slots)
    return slots


class TestReportSlot:
    def test_the_limit_is_two_by_default(self):
        assert REPORT_MAX_CONCURRENT == 2

    def test_an_extra_request_gets_503_with_retry_after(self, monkeypatch):
        _occupy_all_slots(monkeypatch)
        with pytest.raises(HTTPException) as exc_info:
            with report_slot():
                pytest.fail("тело не должно выполняться, пока слотов нет")
        assert exc_info.value.status_code == 503
        assert exc_info.value.headers["Retry-After"] == str(REPORT_RETRY_AFTER_SECONDS)

    def test_the_slot_is_released_when_the_block_raises(self, monkeypatch):
        slots = threading.BoundedSemaphore(1)
        monkeypatch.setattr(report_limits, "_REPORT_SLOTS", slots)
        with pytest.raises(RuntimeError):
            with report_slot():
                raise RuntimeError("сбой при построении отчёта")
        assert slots.acquire(blocking=False), "слот должен освободиться даже при исключении"

    def test_parallel_holders_never_exceed_the_limit(self, monkeypatch):
        """10 потоков одновременно: двое строят отчёт, остальные восемь сразу получают 503 и не ждут в очереди."""
        monkeypatch.setattr(report_limits, "_REPORT_SLOTS", threading.BoundedSemaphore(REPORT_MAX_CONCURRENT))
        gate, lock = threading.Event(), threading.Lock()
        state = {"inside": 0, "peak": 0, "rejected": 0}

        def worker() -> None:
            try:
                with report_slot():
                    with lock:
                        state["inside"] += 1
                        state["peak"] = max(state["peak"], state["inside"])
                    gate.wait(timeout=5)
                    with lock:
                        state["inside"] -= 1
            except HTTPException:
                with lock:
                    state["rejected"] += 1

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 5
        while state["rejected"] < 10 - REPORT_MAX_CONCURRENT and time.monotonic() < deadline:
            time.sleep(0.01)
        gate.set()
        for thread in threads:
            thread.join(timeout=5)
        assert state["peak"] == REPORT_MAX_CONCURRENT
        assert state["rejected"] == 10 - REPORT_MAX_CONCURRENT


class TestEndpoints:
    @pytest.mark.parametrize("path", ["reports/inventory", "reports/structural-appendix", "reports/audit-log"])
    def test_busy_slots_give_503_and_create_no_file(self, client, report_dir, monkeypatch, path):
        _occupy_all_slots(monkeypatch)
        response = client.post(f"{API}/{path}")
        assert response.status_code == 503, response.text
        assert response.headers["Retry-After"] == str(REPORT_RETRY_AFTER_SECONDS)
        assert [p for p in report_dir.rglob("*") if p.is_file()] == []

    def test_template_generation_is_limited_too(self, client, report_dir, monkeypatch):
        config = {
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
        template = client.post(f"{API}/report-templates", json={"name": "Лимит п. 2", "config": config}).json()["id"]
        _occupy_all_slots(monkeypatch)
        assert client.post(f"{API}/report-templates/{template}/generate").status_code == 503

    def test_the_report_is_built_again_once_a_slot_is_free(self, client, report_dir, monkeypatch):
        slots = _occupy_all_slots(monkeypatch)
        assert client.post(f"{API}/reports/inventory").status_code == 503
        slots.release()
        assert client.post(f"{API}/reports/inventory").status_code == 200


def test_contract_every_report_endpoint_cleans_up_inside_the_slot():
    """Новый эндпоинт формирования файла без слота сломает этот тест, а не пул потоков (как контракт слота паролей)."""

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
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "cleanup_before_new_report" and not in_slot(node)
        ]

    offenders = {str(path.relative_to(APP_DIR)): lines for path in (APP_DIR / "api").glob("*.py") if (lines := calls_outside_slot(path))}
    assert offenders == {}


class TestSeparateQuotas:
    """Корень и audit/ — две независимые группы файлов: поток отчётов viewer не вытесняет отчёты аудита."""

    def test_a_flood_of_ordinary_reports_does_not_evict_audit_reports(self, client, report_dir, monkeypatch):
        monkeypatch.setattr(report_cleanup, "REPORT_MAX_FILES", 3)
        monkeypatch.setattr(report_cleanup, "REPORT_RETENTION_DAYS", 0)
        audit_name = client.post(f"{API}/reports/audit-log").json()["file_name"]
        for _ in range(8):
            assert client.post(f"{API}/reports/inventory").status_code == 200
        assert (report_dir / "audit" / audit_name).exists(), "отчёт аудита вытеснен потоком обычных отчётов"
        assert client.get(f"{API}/reports/audit-log/download/{audit_name}").status_code == 200
        assert len(list(report_dir.glob("*.xlsx"))) <= 3

    def test_an_audit_report_makes_room_only_in_its_own_directory(self, client, report_dir, monkeypatch):
        monkeypatch.setattr(report_cleanup, "REPORT_MAX_FILES", 3)
        monkeypatch.setattr(report_cleanup, "REPORT_RETENTION_DAYS", 0)
        for _ in range(3):
            assert client.post(f"{API}/reports/inventory").status_code == 200
        before = sorted(p.name for p in report_dir.glob("*.xlsx"))
        for _ in range(5):
            assert client.post(f"{API}/reports/audit-log").status_code == 200
        assert sorted(p.name for p in report_dir.glob("*.xlsx")) == before, "обычные отчёты не должны страдать от отчётов аудита"
        assert len(list((report_dir / "audit").glob("*.xlsx"))) == 3
