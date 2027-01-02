"""Значения фильтров «колонка = значение» у GET /api/v1/resources/{resource}: неподходящее значение — 422, а не 500 и не
молчаливый пустой список.

Запуск: pytest backend/tests/test_list_filter_values.py -v
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from app.models import Building
from app.registry import MODEL_MAP
from app.services.crud.payload import validate_column_types
from fastapi import HTTPException
from sqlalchemy.inspection import inspect

GARBAGE = (
    "abc",
    "99999999999999999999",
    "-99999999999999999999",
    "9" * 5000,  # длиннее предела int() для строк
    "1.5",
    "2026-13-45",
    "0001-01-01T00:00:00+14:00",  # приведение к UTC выходит за пределы datetime
    "9999-12-31T23:59:59-14:00",
    "\x00",
)


@pytest.mark.parametrize("resource", sorted(MODEL_MAP))
def test_garbage_in_any_column_never_gives_500(client, resource):
    failures = []
    for column in inspect(MODEL_MAP[resource]).columns:
        for value in GARBAGE:
            status = client.get(f"/api/v1/resources/{resource}", params={column.key: value}).status_code
            if status >= 500:
                failures.append((column.key, value[:30], status))
    assert failures == []


@pytest.mark.parametrize(
    ("query", "fragment"),
    [
        ("racks?height_u=99999999999999999999", "height_u"),
        ("racks?height_u=2147483648", "height_u"),
        ("buildings?created_at=abc", "created_at"),
        ("buildings?created_at=9999-12-31T23:59:59-14:00", "created_at"),
        ("devices?oac_certificate_registry_date=31.12.2026", "oac_certificate_registry_date"),
    ],
)
def test_unusable_value_is_422_naming_the_field(client, query, fragment):
    response = client.get(f"/api/v1/resources/{query}")

    assert response.status_code == 422, response.text
    assert fragment in response.json()["detail"]


@pytest.mark.parametrize("height", ["2147483647", "-2147483648", " 42 "])
def test_integer_bounds_are_accepted(client, height):
    assert client.get("/api/v1/resources/racks", params={"height_u": height}).status_code == 200


@pytest.mark.parametrize("offset_hours", [0, 3], ids=["как отдал сервер", "то же мгновение в UTC+3"])
def test_filter_by_timestamp_finds_the_record(client, offset_hours):
    created = client.post("/api/v1/resources/buildings", json={"name": "Корпус"}).json()
    moment = datetime.fromisoformat(created["created_at"]).astimezone(timezone(timedelta(hours=offset_hours)))

    response = client.get("/api/v1/resources/buildings", params={"created_at": moment.isoformat()})

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [created["id"]]


@pytest.mark.parametrize(
    "query",
    ["racks?height_u={value}", "buildings?created_at={value}", "buildings?date_from={value}"],
    ids=["число", "дата фильтра", "граница периода"],
)
def test_error_does_not_echo_a_huge_value(client, query):
    response = client.get(f"/api/v1/resources/{query.format(value='9' * 5000)}")

    assert response.status_code == 422, response.text
    assert len(response.json()["detail"]) < 200
    assert "9…" in response.json()["detail"]


def test_write_check_rejects_a_datetime_the_read_filter_rejects():
    with pytest.raises(HTTPException) as refused:
        validate_column_types(Building, {"created_at": "9999-12-31T23:59:59-14:00"})

    assert refused.value.status_code == 422
