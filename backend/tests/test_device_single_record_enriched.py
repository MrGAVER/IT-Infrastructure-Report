"""GET /devices/{id} отдаёт ту же обогащённую запись, что и список устройств.

Экран «Инвентаризация устройств» после сохранения формы перечитывает одно устройство (stores/devices.ts: refreshOne) и
подставляет его в таблицу. Общий GET /resources/devices/{id} отдаёт «голую» запись без вычисляемых полей (management_ips,
embedded_os_name, vlan_summary, stack_*) — по нему строка после «Сохранить» теряла «ОС» (встроенную) и «IP управления».
Запуск: pytest backend/tests/test_device_single_record_enriched.py -v
"""

from __future__ import annotations

API = "/api/v1"

COMPUTED_KEYS = (
    "management_interface",
    "management_ips",
    "interface_count",
    "embedded_os_name",
    "embedded_os_version",
    "vlan_summary",
    "stack_id",
    "stack_name",
    "stack_position",
)


def _device_with_os_and_management_ip(client) -> dict:
    category_id = client.get(f"{API}/resources/device-categories", params={"limit": 1}).json()["items"][0]["id"]
    device_type = client.post(f"{API}/resources/device-types", json={"name": "Тип для одиночной записи", "category_id": category_id}).json()
    embedded = client.post(f"{API}/resources/embedded-os", json={"name": "IOS XE", "version": "17.9"})
    assert embedded.status_code == 201, embedded.text
    created = client.post(
        f"{API}/resources/devices",
        json={
            "device_type_id": device_type["id"],
            "serial_number": "SN-ONE-1",
            "system_name": "sw-one",
            "embedded_os_id": embedded.json()["id"],
        },
    )
    assert created.status_code == 201, created.text
    device = created.json()
    ports = [{"name": "Gi0/1", "is_management": True, "ips": [{"ip_address": "10.1.1.5", "prefix_length": 24}]}]
    assert client.put(f"{API}/devices/{device['id']}/interfaces", json={"interfaces": ports}).status_code == 200
    return device


def test_single_get_has_the_same_computed_fields_as_the_list(client):
    device = _device_with_os_and_management_ip(client)

    single = client.get(f"{API}/devices/{device['id']}").json()
    listed = next(d for d in client.get(f"{API}/devices").json()["items"] if d["id"] == device["id"])

    assert single["management_ips"] == "10.1.1.5/24"
    assert single["embedded_os_name"] == "IOS XE"
    assert {key: single[key] for key in COMPUTED_KEYS} == {key: listed[key] for key in COMPUTED_KEYS}


def test_single_get_of_an_unknown_device_is_404(client):
    assert client.get(f"{API}/devices/no-such-id").status_code == 404


def test_options_route_is_not_taken_by_the_device_id_route(client):
    """/devices/options объявлен раньше /devices/{id}: «options» не должен читаться как id устройства."""
    r = client.get(f"{API}/devices/options")
    assert r.status_code == 200 and "items" in r.json()


def test_generic_get_stays_plain(client):
    """Общий GET /resources/devices/{id} не менялся: форма порта и страж устаревших данных читают из него колонки."""
    device = _device_with_os_and_management_ip(client)
    assert "management_ips" not in client.get(f"{API}/resources/devices/{device['id']}").json()
