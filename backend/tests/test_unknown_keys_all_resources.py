"""Код-ревью 2.164.0, п. 5: опечатка в имени поля — 422 у любого ресурса, а не «успех» без записи значения.

Раньше `_reject_unknown_keys` вызывалась только для ресурсов со схемой Pydantic (devices, information-systems, vlans); у остальных
~40 ресурсов лишний ключ молча отбрасывался generic CRUD. Проверка идёт по колонкам модели, поэтому от схем не зависит.

Запуск: pytest backend/tests/test_unknown_keys_all_resources.py -v
"""

from __future__ import annotations

import pytest

from app.registry import MODEL_MAP, READONLY_RESOURCES
from app.schemas import RESOURCE_SCHEMAS
from record_version import put_record

API = "/api/v1/resources"


def _created_manufacturer(client, name="Производитель") -> dict:
    response = client.post(f"{API}/manufacturers", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def test_a_typo_in_a_schemaless_resource_is_422_with_a_hint_on_create(client):
    assert "manufacturers" not in RESOURCE_SCHEMAS  # проверка не должна зависеть от схемы
    before = client.get(f"{API}/manufacturers").json()["total"]

    response = client.post(f"{API}/manufacturers", json={"nmae": "Новый производитель"})

    assert response.status_code == 422
    assert "nmae" in response.text and "«name»" in response.text  # назван ключ и подсказано близкое имя
    assert client.get(f"{API}/manufacturers").json()["total"] == before  # ничего не записано


def test_a_typo_in_a_schemaless_resource_is_422_on_update_and_the_record_is_unchanged(client):
    record = _created_manufacturer(client)

    response = put_record(client, f"{API}/manufacturers/{record['id']}", {"name": "Новое имя", "nmae": "x"})

    assert response.status_code == 422
    assert client.get(f"{API}/manufacturers/{record['id']}").json()["name"] == "Производитель"


def test_echoed_read_only_keys_and_service_flags_are_still_accepted(client):
    record = _created_manufacturer(client)
    echo = {**record, "name": "Переименован"}  # «прочитал — поправил — отправил обратно»: id, created_at, updated_at внутри

    response = put_record(client, f"{API}/manufacturers/{record['id']}", echo)

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Переименован"


def test_the_stale_record_guard_key_is_still_accepted(client):
    record = _created_manufacturer(client)
    response = put_record(
        client, f"{API}/manufacturers/{record['id']}", {"name": "Со сверкой", "expected_updated_at": record["updated_at"]}
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("resource", ["vlans", "information-systems"])
def test_resources_with_a_schema_keep_rejecting_unknown_keys(client, resource):
    response = client.post(f"{API}/{resource}", json={"no_such_field": 1})
    assert response.status_code == 422
    assert "no_such_field" in response.text


def test_every_writable_resource_rejects_an_unknown_key(client):
    """Ни один ресурс не должен «проглатывать» лишний ключ: у каждого имя проверяется до записи."""
    offenders = []
    for resource in sorted(set(MODEL_MAP) - READONLY_RESOURCES):
        response = client.post(f"{API}/{resource}", json={"definitely_not_a_column": 1})
        if response.status_code != 422 or "definitely_not_a_column" not in response.text:
            offenders.append((resource, response.status_code))
    assert offenders == []


@pytest.mark.parametrize(
    ("resource", "legacy_key"),
    [("open-ports", "port"), ("open-ports", "protocol"), ("connections", "purpose")],
)
def test_legacy_keys_of_old_clients_are_still_tolerated_on_their_own_resource(client, resource, legacy_key):
    """Эти ключи сервер осознанно игнорирует (значение берётся из справочника / поле заменено): отказ сломал бы прежних клиентов."""
    response = client.post(f"{API}/{resource}", json={legacy_key: "x"})
    assert "неизвестные поля" not in response.text  # дошло до обычной проверки обязательных полей, а не до отказа по ключу


@pytest.mark.parametrize("legacy_key", ["port", "protocol", "purpose"])
def test_the_legacy_allowance_does_not_leak_to_other_resources(client, legacy_key):
    response = client.post(f"{API}/manufacturers", json={"name": "Утечка", legacy_key: "x"})
    assert response.status_code == 422 and legacy_key in response.text
