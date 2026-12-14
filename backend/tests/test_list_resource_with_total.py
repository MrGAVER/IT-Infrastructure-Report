"""Код-ревью 2.164.0, п. 9: постраничное чтение без COUNT(*) на каждой странице.

Экспорт журнала аудита читает до 20 страниц по 5000 строк и определяет конец по неполной странице, а list_resource считал на каждой
странице весь отфильтрованный набор заново. Параметр with_total=False пропускает подсчёт; по умолчанию (интерфейс) он включён.

Запуск: pytest backend/tests/test_list_resource_with_total.py -v
"""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import event

from app.models import AuditLog
from app.services import audit_export
from app.services.crud import list_resource


@contextmanager
def _captured_sql(session):
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _count_queries(statements: list[str]) -> int:
    return sum("count(" in statement for statement in statements)


@pytest.fixture()
def manufacturers(client) -> None:
    for number in range(5):
        assert client.post("/api/v1/resources/manufacturers", json={"name": f"Производитель {number}"}).status_code == 201


def test_total_is_counted_by_default(manufacturers, db_session):
    with _captured_sql(db_session) as statements:
        page = list_resource("manufacturers", db_session, limit=2)

    assert page["total"] >= 5 and len(page["items"]) == 2
    assert _count_queries(statements) == 1


def test_without_total_no_count_query_is_issued_and_the_page_is_identical(manufacturers, db_session):
    expected = list_resource("manufacturers", db_session, offset=1, limit=3)

    with _captured_sql(db_session) as statements:
        page = list_resource("manufacturers", db_session, offset=1, limit=3, with_total=False)

    assert _count_queries(statements) == 0
    assert page["total"] is None
    assert page["items"] == expected["items"]
    assert (page["offset"], page["limit"]) == (1, 3)


def test_the_list_endpoint_still_returns_total(manufacturers, client):
    body = client.get("/api/v1/resources/manufacturers", params={"limit": 2}).json()
    assert isinstance(body["total"], int) and body["total"] >= 5


def test_audit_export_reads_every_page_without_counting(client, db_session, monkeypatch):
    for number in range(5):
        client.post("/api/v1/resources/manufacturers", json={"name": f"Для аудита {number}"})
    all_rows = db_session.query(AuditLog).count()
    assert all_rows >= 5
    monkeypatch.setattr(audit_export, "EXPORT_PAGE_SIZE", 2)  # несколько страниц, в том числе неполная последняя

    with _captured_sql(db_session) as statements:
        exported = list(audit_export._audit_rows(db_session, None, None, None))

    assert len(exported) == all_rows
    assert _count_queries(statements) == 0
    assert len(statements) >= all_rows // 2  # страницы действительно читались порциями
