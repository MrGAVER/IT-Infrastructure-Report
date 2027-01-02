"""Списки, из которых формы редактирования берут запись, отдают её версию: без `updated_at` форме нечего прислать в
`expected_updated_at`, и сервер отказал бы в сохранении.

Запуск: pytest backend/tests/test_form_sources_expose_version.py -v
"""

from __future__ import annotations

import pytest

API = "/api/v1"


def _created(client, resource: str, **fields) -> str:
    response = client.post(f"{API}/resources/{resource}", json=fields)
    assert response.status_code in (200, 201), f"{resource}: {response.text}"
    return response.json()["id"]


def _device_fields(client) -> dict[str, str]:
    category = _created(client, "device-categories", name="Категория-тест")
    return {"serial_number": "SN-1", "device_type_id": _created(client, "device-types", name="Тип-тест", category_id=category)}


def _version(client, resource: str, item_id: str) -> str:
    return client.get(f"{API}/resources/{resource}/{item_id}").json()["updated_at"]


def _room_fields(client) -> dict[str, str]:
    return {"name": "101", "building_id": _created(client, "buildings", name="Корпус комнаты")}


def _rack_fields(client) -> dict[str, str]:
    return {"name": "Стойка-1", "room_id": _created(client, "rooms", **_room_fields(client))}


def _connection_fields(client) -> dict[str, str]:
    category = _created(client, "device-categories", name="Категория-связи")
    device_type = _created(client, "device-types", name="Тип-связи", category_id=category)
    ports = []
    for serial in ("SN-A", "SN-B"):
        device = _created(client, "devices", serial_number=serial, device_type_id=device_type)
        ports.append(_created(client, "interfaces", physical_device_id=device, name="eth0"))
    cable = client.get(f"{API}/resources/connection-types").json()["items"][0]["id"]
    return {"source_interface_id": ports[0], "destination_interface_id": ports[1], "connection_type_id": cable}


def _items(payload) -> list[dict]:
    return payload if isinstance(payload, list) else payload["items"]


def _vlan_definitions(payload) -> list[dict]:
    return [definition for group in payload["items"] for definition in group["definitions"]]


@pytest.mark.parametrize(
    ("resource", "fields", "source", "extract"),
    [
        ("vlans", {"vlan_id": 10, "name": "users"}, "/vlan-dashboard", _vlan_definitions),
        ("devices", _device_fields, "/devices", _items),
        ("vms", {"name": "vm-1"}, "/vms", _items),
        ("information-systems", {"name": "ИС-1"}, "/information-systems", _items),
        ("containers", {"name": "c-1"}, "/resources/containers", _items),
        ("vlan-domains", {"name": "Домен"}, "/resources/vlan-domains", _items),
        ("device-stacks", {"name": "Стек"}, "/resources/device-stacks", _items),
        ("buildings", {"name": "Корпус"}, "/resources/buildings", _items),
        ("manufacturers", {"name": "Вендор"}, "/resources/manufacturers", _items),
        ("rooms", _room_fields, "/resources/rooms", _items),
        ("racks", _rack_fields, "/resources/racks", _items),
        ("structural-units", {"name": "Отдел"}, "/resources/structural-units", _items),
        ("connections", _connection_fields, "/resources/connections", _items),
        ("connections", _connection_fields, "/connections", _items),
    ],
)
def test_list_behind_the_form_carries_the_version(client, resource, fields, source, extract):
    item_id = _created(client, resource, **(fields(client) if callable(fields) else fields))

    item = next(item for item in extract(client.get(f"{API}{source}").json()) if item["id"] == item_id)

    assert item.get("updated_at") == _version(client, resource, item_id)


def test_single_device_carries_the_version(client):
    item_id = _created(client, "devices", **_device_fields(client))

    assert client.get(f"{API}/devices/{item_id}").json().get("updated_at") == _version(client, "devices", item_id)
