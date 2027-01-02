"""Понятные сообщения о нарушении ограничений БД (services/integrity_explain.py).

На любое нарушение клиент раньше получал одну общую фразу. Теперь в 409 INTEGRITY_ERROR — раздел, подписи полей, значения из запроса и
существующая запись, с которой конфликт, а имена таблиц, ограничений и текст драйвера по-прежнему не отдаются.
Запуск: pytest backend/tests/test_integrity_messages.py -v
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.services import integrity as integrity_module
from app.services.integrity import GENERIC_INTEGRITY_MESSAGE, integrity_error_response
from app.services.integrity_explain import parse_violation
from record_version import put_record

API = "/api/v1"
LEAKS = ("constraint", "uq_", "vlans", "domain_id", "unique", "sqlite", "psycopg")


def _error(text: str) -> IntegrityError:
    return IntegrityError("INSERT ...", {}, Exception(text))


def _postgres(sqlstate: str, table: str, detail: str = "", column: str | None = None) -> IntegrityError:
    diag = SimpleNamespace(table_name=table, message_detail=detail, column_name=column)
    driver = type("PgError", (Exception,), {})("driver text")
    driver.sqlstate, driver.diag = sqlstate, diag  # type: ignore[attr-defined]
    return IntegrityError("INSERT ...", {}, driver)


def _message(response) -> str:
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "INTEGRITY_ERROR"
    text = detail["message"]
    assert not [word for word in LEAKS if word in text.lower()], text
    return text


def _domain(client, name: str = "Домен 1") -> dict:
    return client.post(f"{API}/resources/vlan-domains", json={"name": name}).json()


def _vlan(client, number: int, name: str, domain_id: str | None = None):
    return client.post(f"{API}/resources/vlans", json={"vlan_id": number, "name": name, "domain_id": domain_id})


# ----- разбор ошибки драйвера -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "table", "columns"),
    [
        ("UNIQUE constraint failed: vlans.domain_id, vlans.vlan_id", "unique", "vlans", ("domain_id", "vlan_id")),
        ("NOT NULL constraint failed: vlans.name", "not_null", "vlans", ("name",)),
        ("FOREIGN KEY constraint failed", "foreign_key", None, ()),
        ("CHECK constraint failed: ck_something", "check", None, ()),
        ("что-то другое", "other", None, ()),
    ],
)
def test_sqlite_messages_are_parsed(text, kind, table, columns):
    violation = parse_violation(_error(text))
    assert (violation.kind, violation.table, violation.columns) == (kind, table, columns)


def test_postgres_errors_are_parsed_by_sqlstate_and_diag():
    unique = parse_violation(_postgres("23505", "vlans", "Key (domain_id, vlan_id)=(abc, 30) already exists."))
    assert (unique.kind, unique.table, unique.columns) == ("unique", "vlans", ("domain_id", "vlan_id"))
    assert parse_violation(_postgres("23502", "vlans", column="name")).columns == ("name",)
    referenced = parse_violation(_postgres("23503", "interface_vlans", 'Key (id)=(1) is still referenced from table "interface_vlans".'))
    assert referenced.kind == "foreign_key" and referenced.still_referenced and referenced.other_table == "interface_vlans"
    assert parse_violation(_postgres("23514", "vlans")).kind == "check"


# ----- сообщения через API -----------------------------------------------------------------------------------------------------


def test_duplicate_vlan_in_a_domain_names_the_fields_and_the_existing_record(client):
    domain = _domain(client)
    _vlan(client, 30, "первый", domain["id"])

    text = _message(_vlan(client, 30, "второй", domain["id"]))

    assert "в разделе «VLAN»" in text
    assert "«Домен VLAN» = «Домен 1»" in text and "«VLAN ID» = 30" in text
    assert "Уже существует:" in text and "Наименование: «первый»" in text


def test_edit_into_a_duplicate_does_not_report_the_record_itself(client):
    domain = _domain(client)
    _vlan(client, 30, "первый", domain["id"])
    other = _vlan(client, 31, "второй", domain["id"]).json()

    text = _message(put_record(client, f"{API}/resources/vlans/{other['id']}", {"vlan_id": 30}))

    assert "Наименование: «первый»" in text and "«второй»" not in text


def test_simple_duplicate_in_another_section(client):
    client.post(f"{API}/resources/manufacturers", json={"name": "Дубль"})

    text = _message(client.post(f"{API}/resources/manufacturers", json={"name": "Дубль"}))

    assert "в разделе «Производители»" in text and "«Наименование» = «Дубль»" in text


def test_missing_related_record_is_named(client):
    text = _message(_vlan(client, 40, "без домена", "no-such-domain"))

    assert "«Домен VLAN»" in text and "не существует" in text


def test_a_vlan_outside_domains_is_not_a_conflict_for_the_same_number_in_a_domain(client):
    _vlan(client, 50, "локальный")

    assert _vlan(client, 50, "в домене", _domain(client)["id"]).status_code == 201


# ----- запасные пути -----------------------------------------------------------------------------------------------------------


def test_unrecognised_error_keeps_the_generic_message_and_leaks_nothing():
    error = integrity_error_response("vlans", _error("что-то совсем другое uq_secret"))

    assert error.detail == {"code": "INTEGRITY_ERROR", "message": GENERIC_INTEGRITY_MESSAGE}


def test_text_without_table_still_gives_a_section_but_no_driver_text(caplog):
    error = integrity_error_response("manufacturers", _error('duplicate key value violates unique constraint "uq_secret"'))

    assert "Производители" in error.detail["message"] and "uq_secret" not in str(error.detail)


def test_failure_while_explaining_falls_back_to_the_generic_message(monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("не удалось прочитать базу")

    monkeypatch.setattr(integrity_module, "explain_integrity_error", broken)

    error = integrity_error_response("vlans", _error("UNIQUE constraint failed: vlans.vlan_id"))

    assert isinstance(error, HTTPException) and error.detail["message"] == GENERIC_INTEGRITY_MESSAGE


def test_delete_fallback_says_the_record_is_in_use(client, monkeypatch):
    manufacturer = client.post(f"{API}/resources/manufacturers", json={"name": "Занятый"}).json()
    category_id = client.get(f"{API}/resources/device-categories", params={"limit": 1}).json()["items"][0]["id"]
    device_type = client.post(f"{API}/resources/device-types", json={"name": "Тип", "category_id": category_id}).json()
    client.post(
        f"{API}/resources/device-models", json={"manufacturer_id": manufacturer["id"], "device_type_id": device_type["id"], "model": "M1"}
    )
    monkeypatch.setattr(
        "app.services.crud.deletion.assert_deletable", lambda *args, **kwargs: None
    )  # защиту приложения обходим: запасной путь БД

    text = _message(client.delete(f"{API}/resources/manufacturers/{manufacturer['id']}"))

    assert "используется другими записями" in text
