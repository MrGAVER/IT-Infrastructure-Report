"""Код-ревью F-03: защита от потерянных обновлений охватывает и вложенные коллекции записи.

`expected_updated_at` сверяется с `updated_at` самой записи, а формы устройства, ВМ и ИС сохраняют порты, VLAN, IP и ПО отдельными PUT с
семантикой полной замены, которые версию родителя не двигали: вкладка со старым токеном проходила проверку и затирала чужую правку.
Теперь реальная правка вложенного списка сдвигает версию родителя (services/crud/versioning.py), а повторное сохранение без правок — нет.

Запуск: pytest backend/tests/test_review_p3_nested_collection_version.py -v
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from app.constants import ErrorCode
from app.models import Manufacturer
from app.services.crud import versioning
from app.services.crud.versioning import touch_parent, track_nested_changes

API = "/api/v1"


def _device(client, serial: str = "NV-1") -> dict:
    categories = client.get(f"{API}/resources/device-categories").json()["items"]
    device_type = client.post(f"{API}/resources/device-types", json={"name": f"Тип {serial}", "category_id": categories[0]["id"]}).json()
    response = client.post(f"{API}/resources/devices", json={"device_type_id": device_type["id"], "serial_number": serial})
    assert response.status_code == 201, response.text
    return response.json()


def _vm(client, name: str = "ВМ версии") -> dict:
    response = client.post(f"{API}/resources/vms", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _information_system(client, name: str = "ИС версии") -> dict:
    response = client.post(f"{API}/resources/information-systems", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _version(client, resource: str, item_id: str) -> str:
    response = client.get(f"{API}/resources/{resource}/{item_id}")
    assert response.status_code == 200, response.text
    return response.json()["updated_at"]


def _put_with_token(client, resource: str, item_id: str, token: str, body: dict):
    return client.put(f"{API}/resources/{resource}/{item_id}", json={**body, "expected_updated_at": token})


def _assert_stale(response) -> None:
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == ErrorCode.STALE_RECORD


# --- touch_parent ---------------------------------------------------------------------------------------------------------------


def test_touch_parent_moves_the_version_forward_by_at_least_a_millisecond(monkeypatch):
    """Сверка токена идёт с точностью до миллисекунды: правка в ту же миллисекунду не должна оставить прежнюю версию."""
    before = datetime(2026, 11, 22, 12, 0, 0, 123_400)
    parent = SimpleNamespace(updated_at=before)
    monkeypatch.setattr(versioning, "utcnow_naive", lambda: before)  # «сейчас» совпало с прежней версией
    touch_parent(parent)
    assert parent.updated_at >= before + timedelta(milliseconds=1)
    assert parent.updated_at.replace(microsecond=parent.updated_at.microsecond // 1000 * 1000) != before.replace(microsecond=123_000)


def test_touch_parent_survives_a_clock_that_went_backwards(monkeypatch):
    before = datetime(2026, 11, 22, 12, 0, 0)
    parent = SimpleNamespace(updated_at=before)
    monkeypatch.setattr(versioning, "utcnow_naive", lambda: before - timedelta(hours=1))
    touch_parent(parent)
    assert parent.updated_at > before


def test_touch_parent_uses_the_current_time_when_it_is_later(monkeypatch):
    now = datetime(2026, 11, 22, 12, 30, 0)
    parent = SimpleNamespace(updated_at=datetime(2026, 11, 22, 12, 0, 0))
    monkeypatch.setattr(versioning, "utcnow_naive", lambda: now)
    touch_parent(parent)
    assert parent.updated_at == now


def test_touch_parent_sets_the_version_of_a_record_that_has_none(monkeypatch):
    now = datetime(2026, 11, 22, 12, 30, 0)
    parent = SimpleNamespace(updated_at=None)
    monkeypatch.setattr(versioning, "utcnow_naive", lambda: now)
    touch_parent(parent)
    assert parent.updated_at == now


# --- track_nested_changes -------------------------------------------------------------------------------------------------------


@pytest.fixture()
def saved_manufacturer(db_session) -> Manufacturer:
    row = Manufacturer(name="Исходное имя")
    db_session.add(row)
    db_session.commit()
    return row


def test_tracker_ignores_assigning_the_same_value(db_session, saved_manufacturer):
    with track_nested_changes(db_session) as nested:
        saved_manufacturer.name = "Исходное имя"
    assert nested.changed is False


def test_tracker_sees_a_changed_value(db_session, saved_manufacturer):
    with track_nested_changes(db_session) as nested:
        saved_manufacturer.name = "Новое имя"
    assert nested.changed is True


def test_tracker_sees_created_and_deleted_rows(db_session, saved_manufacturer):
    with track_nested_changes(db_session) as created:
        db_session.add(Manufacturer(name="Добавленный"))
    assert created.changed is True
    with track_nested_changes(db_session) as deleted:
        db_session.delete(saved_manufacturer)
    assert deleted.changed is True


def test_tracker_does_not_count_the_parent_itself(db_session, saved_manufacturer):
    with track_nested_changes(db_session, ignore=saved_manufacturer) as nested:
        saved_manufacturer.name = "Правка самого родителя"
    assert nested.changed is False


def test_tracker_detaches_its_listener_even_after_an_error(db_session):
    listeners_before = len(db_session.dispatch.after_flush)
    with pytest.raises(RuntimeError):
        with track_nested_changes(db_session):
            assert len(db_session.dispatch.after_flush) == listeners_before + 1
            raise RuntimeError("сбой внутри блока")
    assert len(db_session.dispatch.after_flush) == listeners_before, "обработчик остался на сессии после сбоя"


# --- порты устройства -------------------------------------------------------------------------------------------------------------


def test_syncing_ports_moves_the_device_version_and_a_stale_form_gets_409(client):
    device = _device(client)
    token = _version(client, "devices", device["id"])  # форма Б открыта до правки портов формой А

    assert client.put(f"{API}/devices/{device['id']}/interfaces", json={"interfaces": [{"name": "Gi0/1"}]}).status_code == 200
    assert _version(client, "devices", device["id"]) != token, "правка портов сдвигает версию устройства"

    _assert_stale(_put_with_token(client, "devices", device["id"], token, {"system_name": "Правка Б"}))


def _as_the_form_resends(items: list[dict]) -> dict:
    """Тело повторного «Сохранить»: форма шлёт id существующих портов и IP (строка без id — новая запись, то есть настоящая правка)."""
    return {
        "interfaces": [
            {
                "id": item["id"],
                "name": item["name"],
                "ips": [
                    {"id": ip["id"], "ip_address": ip["ip_address"], "prefix_length": ip["prefix_length"]} for ip in item.get("ips", [])
                ],
            }
            for item in items
        ]
    }


def test_resaving_unchanged_ports_keeps_the_version(client):
    """Форма шлёт полное состояние при каждом «Сохранить»: без правок другая вкладка не должна получать ложный конфликт."""
    device = _device(client)
    body = {"interfaces": [{"name": "Gi0/1", "ips": [{"ip_address": "10.0.0.1", "prefix_length": 24}]}, {"name": "Gi0/2"}]}
    saved_items = client.put(f"{API}/devices/{device['id']}/interfaces", json=body).json()["items"]
    saved = _version(client, "devices", device["id"])

    again = client.put(f"{API}/devices/{device['id']}/interfaces", json=_as_the_form_resends(saved_items))
    assert again.status_code == 200, again.text
    assert _version(client, "devices", device["id"]) == saved


def test_changing_a_nested_ip_moves_the_device_version(client):
    device = _device(client)
    body = {"interfaces": [{"name": "Gi0/1", "ips": [{"ip_address": "10.0.0.1", "prefix_length": 24}]}]}
    saved_items = client.put(f"{API}/devices/{device['id']}/interfaces", json=body).json()["items"]
    saved = _version(client, "devices", device["id"])

    edited = _as_the_form_resends(saved_items)
    edited["interfaces"][0]["ips"][0]["ip_address"] = "10.0.0.2"
    assert client.put(f"{API}/devices/{device['id']}/interfaces", json=edited).status_code == 200
    assert _version(client, "devices", device["id"]) != saved


def test_adding_a_port_to_the_saved_state_moves_the_device_version(client):
    device = _device(client)
    saved_items = client.put(f"{API}/devices/{device['id']}/interfaces", json={"interfaces": [{"name": "Gi0/1"}]}).json()["items"]
    saved = _version(client, "devices", device["id"])

    grown = _as_the_form_resends(saved_items)
    grown["interfaces"].append({"name": "Gi0/2"})
    assert client.put(f"{API}/devices/{device['id']}/interfaces", json=grown).status_code == 200
    assert _version(client, "devices", device["id"]) != saved


def test_a_rejected_ports_sync_leaves_the_version_alone(client):
    device = _device(client)
    saved = _version(client, "devices", device["id"])
    rejected = client.put(
        f"{API}/devices/{device['id']}/interfaces", json={"interfaces": [{"name": "Gi0/1", "ips": [{"ip_address": "999.1.1.1"}]}]}
    )
    assert rejected.status_code == 422
    assert _version(client, "devices", device["id"]) == saved


def test_the_editor_who_refreshes_the_token_after_nested_steps_can_save_again(client):
    """Цепочка формы: сохранить запись → синхронизировать порты → перечитать токен → повторное сохранение проходит."""
    device = _device(client)
    token = _version(client, "devices", device["id"])
    assert _put_with_token(client, "devices", device["id"], token, {"system_name": "SW-A"}).status_code == 200
    assert client.put(f"{API}/devices/{device['id']}/interfaces", json={"interfaces": [{"name": "Gi0/1"}]}).status_code == 200

    stale_own_token = token
    _assert_stale(_put_with_token(client, "devices", device["id"], stale_own_token, {"system_name": "SW-B"}))
    fresh = _version(client, "devices", device["id"])
    assert _put_with_token(client, "devices", device["id"], fresh, {"system_name": "SW-B"}).status_code == 200


# --- VLAN устройства --------------------------------------------------------------------------------------------------------------


def test_syncing_device_vlans_moves_the_device_version(client):
    device = _device(client, "NV-VLAN")
    vlan = client.post(f"{API}/resources/vlans", json={"vlan_id": 10, "name": "vlan-10"}).json()
    token = _version(client, "devices", device["id"])

    assert client.put(f"{API}/devices/{device['id']}/vlans", json={"vlans": [{"vlan_id": vlan["id"]}]}).status_code == 200
    assert _version(client, "devices", device["id"]) != token
    _assert_stale(_put_with_token(client, "devices", device["id"], token, {"system_name": "Правка Б"}))


def test_resaving_the_same_device_vlans_keeps_the_version(client):
    device = _device(client, "NV-VLAN2")
    vlan = client.post(f"{API}/resources/vlans", json={"vlan_id": 20, "name": "vlan-20"}).json()
    body = {"vlans": [{"vlan_id": vlan["id"], "ip_address": "10.0.20.1", "prefix_length": 24}]}
    assert client.put(f"{API}/devices/{device['id']}/vlans", json=body).status_code == 200
    saved = _version(client, "devices", device["id"])

    assert client.put(f"{API}/devices/{device['id']}/vlans", json=body).status_code == 200
    assert _version(client, "devices", device["id"]) == saved


# --- списки ВМ ------------------------------------------------------------------------------------------------------------------


def test_syncing_vm_ip_addresses_moves_the_vm_version(client):
    vm = _vm(client)
    token = _version(client, "vms", vm["id"])

    body = {"ip_addresses": [{"ip_address": "10.1.0.5", "prefix_length": 24}]}
    response = client.put(f"{API}/vms/{vm['id']}/ip-addresses", json=body)
    assert response.status_code == 200, response.text
    assert _version(client, "vms", vm["id"]) != token
    _assert_stale(_put_with_token(client, "vms", vm["id"], token, {"name": vm["name"], "description": "Правка Б"}))


def test_resaving_the_same_vm_ip_addresses_keeps_the_version(client):
    vm = _vm(client, "ВМ без правок")
    body = {"ip_addresses": [{"ip_address": "10.1.0.6", "prefix_length": 24}]}
    saved_items = client.put(f"{API}/vms/{vm['id']}/ip-addresses", json=body).json()["items"]
    saved = _version(client, "vms", vm["id"])

    same = {"ip_addresses": [{"id": saved_items[0]["id"], "ip_address": "10.1.0.6", "prefix_length": 24}]}
    assert client.put(f"{API}/vms/{vm['id']}/ip-addresses", json=same).status_code == 200
    assert _version(client, "vms", vm["id"]) == saved


def test_removing_the_last_vm_row_moves_the_vm_version(client):
    vm = _vm(client, "ВМ с удалением")
    client.put(f"{API}/vms/{vm['id']}/ip-addresses", json={"ip_addresses": [{"ip_address": "10.1.0.7", "prefix_length": 24}]})
    saved = _version(client, "vms", vm["id"])

    assert client.put(f"{API}/vms/{vm['id']}/ip-addresses", json={"ip_addresses": []}).status_code == 200
    assert _version(client, "vms", vm["id"]) != saved


# --- детали ИС --------------------------------------------------------------------------------------------------------------------


def test_syncing_information_system_details_moves_the_system_version(client):
    system = _information_system(client)
    department = client.post(f"{API}/resources/departments", json={"name": "Отдел версий"}).json()
    token = _version(client, "information-systems", system["id"])

    response = client.put(
        f"{API}/resources/information-systems/{system['id']}/details", json={"departments": [{"department_id": department["id"]}]}
    )
    assert response.status_code == 200, response.text
    assert _version(client, "information-systems", system["id"]) != token
    _assert_stale(_put_with_token(client, "information-systems", system["id"], token, {"name": system["name"], "description": "Правка Б"}))


def test_resaving_unchanged_information_system_details_keeps_the_version(client):
    system = _information_system(client, "ИС без правок")
    department = client.post(f"{API}/resources/departments", json={"name": "Отдел без правок"}).json()
    first = client.put(
        f"{API}/resources/information-systems/{system['id']}/details", json={"departments": [{"department_id": department["id"]}]}
    ).json()
    saved = _version(client, "information-systems", system["id"])

    same = {"departments": [{"id": first["departments"][0]["id"], "department_id": department["id"]}]}
    assert client.put(f"{API}/resources/information-systems/{system['id']}/details", json=same).status_code == 200
    assert _version(client, "information-systems", system["id"]) == saved


# --- VLAN порта (код-ревью A-1) ------------------------------------------------------------------------------------------------------


def _device_with_vlans(client, serial: str, vlan_numbers: tuple[int, ...] = (10, 20)) -> tuple[dict, list[dict]]:
    """Устройство с собственными VLAN (порт может получить только допустимые для устройства)."""
    device = _device(client, serial)
    vlans = [client.post(f"{API}/resources/vlans", json={"vlan_id": number, "name": f"vlan-{number}"}).json() for number in vlan_numbers]
    response = client.put(f"{API}/devices/{device['id']}/vlans", json={"vlans": [{"vlan_id": vlan["id"]} for vlan in vlans]})
    assert response.status_code == 200, response.text
    return device, vlans


def _put_ports(client, device_id: str, interfaces: list[dict]) -> list[dict]:
    response = client.put(f"{API}/devices/{device_id}/interfaces", json={"interfaces": interfaces})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _resend_port(item: dict, *, vlan_ids: list[str]) -> dict:
    """Повторное «Сохранить» порта как делает форма: id, имя, режим и список VLAN (список VLAN ответ PUT не содержит — задаётся явно)."""
    return {"id": item["id"], "name": item["name"], "vlan_mode": item["vlan_mode"], "vlan_ids": vlan_ids}


def test_a1_resaving_unchanged_port_with_vlan_keeps_the_version(client):
    """Повторное «Сохранить» порта с VLAN без изменений не должно давать другой вкладке ложный STALE_RECORD."""
    device, vlans = _device_with_vlans(client, "NV-A1-SAME")
    items = _put_ports(client, device["id"], [{"name": "Gi0/1", "vlan_mode": "trunk", "vlan_ids": [vlans[0]["id"]]}])
    saved = _version(client, "devices", device["id"])

    _put_ports(client, device["id"], [_resend_port(items[0], vlan_ids=[vlans[0]["id"]])])
    assert _version(client, "devices", device["id"]) == saved


def test_a1_removing_all_vlans_of_a_port_moves_the_version(client):
    """Удаление всех VLAN порта — реальная правка: устаревшая вкладка обязана получить конфликт, а не затереть её."""
    device, vlans = _device_with_vlans(client, "NV-A1-CLEAR")
    items = _put_ports(client, device["id"], [{"name": "Gi0/1", "vlan_mode": "trunk", "vlan_ids": [vlans[0]["id"]]}])
    token = _version(client, "devices", device["id"])

    _put_ports(client, device["id"], [_resend_port(items[0], vlan_ids=[])])
    assert _version(client, "devices", device["id"]) != token
    _assert_stale(_put_with_token(client, "devices", device["id"], token, {"system_name": "Устаревшая вкладка"}))


# --- матрица вложенных изменений (код-ревью A-1, критерий 2) ----------------------------------------------------------------------
# Для каждого вида вложенных данных устройства: настоящая правка двигает версию устройства, повторное «Сохранить» тех же данных — нет.
# Список видов — параметры теста: новый вид вложенных данных добавляется одной строкой.


@dataclass
class _World:
    """Устройство с портами всех видов вложенных данных и всё, что нужно, чтобы править их по одному."""

    client: Any
    device: dict
    v10: str
    v20: str
    ssh: str
    http: str
    peer_port: dict
    connection_type: dict

    @property
    def interfaces_url(self) -> str:
        return f"{API}/devices/{self.device['id']}/interfaces"

    def version(self) -> str:
        return _version(self.client, "devices", self.device["id"])


def _protocol_entry(client, port: int, protocol_type: str) -> dict:
    items = client.get(f"{API}/resources/protocol-port-catalog", params={"limit": 1000}).json()["items"]
    found = next((x for x in items if x["port"] == port and x["protocol_type"] == protocol_type), None)
    return found or client.post(f"{API}/resources/protocol-port-catalog", json={"port": port, "protocol_type": protocol_type}).json()


def _initial_body(world: _World) -> dict:
    """Начальное состояние: порты с VLAN, IP, открытыми портами, подинтерфейсом, группой и подключением."""
    return {
        "interfaces": [
            {
                "name": "Gi0/1",
                "vlan_mode": "trunk",
                "vlan_ids": [world.v10, world.v20],
                "ips": [{"ip_address": "10.0.0.1", "prefix_length": 24}],
                "open_ports": [{"protocol_catalog_id": world.ssh}],
                "subinterfaces": [{"name": "Gi0/1.10", "vlan_id": world.v10, "ips": [{"ip_address": "10.0.10.1", "prefix_length": 24}]}],
            },
            {"name": "Gi0/2", "vlan_mode": "trunk"},
            {"name": "Gi0/3", "vlan_mode": "access", "vlan_ids": [world.v10]},
            {"name": "Gi0/4", "group_key": "g1"},
            {
                "name": "Gi0/5",
                "connection": {
                    "peer_interface_id": world.peer_port["id"],
                    "connection_type_id": world.connection_type["id"],
                    "description": "линия",
                },
            },
        ],
        "groups": [{"key": "g1", "name": "Группа", "vlan_mode": "trunk", "vlan_ids": [world.v10]}],
    }


def _stored_vlan_ids(world: _World, port_id: str) -> list[str]:
    links = world.client.get(f"{API}/resources/interface-vlans", params={"limit": 1000}).json()["items"]
    return sorted(link["vlan_id"] for link in links if link["interface_id"] == port_id)


def _resent_body(world: _World, response: dict) -> dict:
    """Тело повторного «Сохранить»: форма шлёт то, что получила от сервера (id существующих строк, значения без правок)."""
    connections = world.client.get(f"{API}/resources/connections", params={"limit": 1000}).json()["items"]
    interfaces = []
    for item in response["items"]:
        port = {
            "id": item["id"],
            "name": item["name"],
            "group_key": item["group_id"],
            "vlan_mode": item["vlan_mode"],
            "all_vlans": item["all_vlans"],
            "vlan_ids": _stored_vlan_ids(world, item["id"]),
            "ips": [{"id": ip["id"], "ip_address": ip["ip_address"], "prefix_length": ip["prefix_length"]} for ip in item["ips"]],
            "open_ports": [{"id": op["id"], "protocol_catalog_id": op["protocol_catalog_id"]} for op in item["open_ports"]],
            "subinterfaces": [
                {
                    "id": sub["id"],
                    "name": sub["name"],
                    "vlan_id": sub["vlan_id"],
                    "ips": [{"id": ip["id"], "ip_address": ip["ip_address"], "prefix_length": ip["prefix_length"]} for ip in sub["ips"]],
                }
                for sub in item["subinterfaces"]
            ],
        }
        link = next((c for c in connections if item["id"] in (c["source_interface_id"], c["destination_interface_id"])), None)
        if link is not None:
            peer_id = link["destination_interface_id"] if link["source_interface_id"] == item["id"] else link["source_interface_id"]
            port["connection"] = {
                "peer_interface_id": peer_id,
                "connection_type_id": link["connection_type_id"],
                "description": link["description"],
            }
        interfaces.append(port)
    groups = [
        {"key": g["id"], "id": g["id"], "name": g["name"], "vlan_mode": g["vlan_mode"], "vlan_ids": list(g["vlan_ids"])}
        for g in response["groups"]
    ]
    return {"interfaces": interfaces, "groups": groups}


def _port_of(body: dict, name: str) -> dict:
    return next(port for port in body["interfaces"] if port["name"] == name)


# Правки по одной: (идентификатор случая, функция, меняющая тело повторного «Сохранить» так, чтобы изменилось ровно одно)
_NESTED_EDITS: list[tuple[str, Callable[[dict, _World], None]]] = [
    ("vlan: добавить порту", lambda b, w: _port_of(b, "Gi0/2").update(vlan_ids=[w.v10])),
    ("vlan: убрать один", lambda b, w: _port_of(b, "Gi0/1").update(vlan_ids=[w.v10])),
    ("vlan: убрать все", lambda b, w: _port_of(b, "Gi0/3").update(vlan_ids=[])),
    ("vlan: сменить режим", lambda b, w: _port_of(b, "Gi0/3").update(vlan_mode="trunk")),
    ("ip: добавить", lambda b, w: _port_of(b, "Gi0/2").update(ips=[{"ip_address": "10.0.2.1", "prefix_length": 24}])),
    ("ip: изменить", lambda b, w: _port_of(b, "Gi0/1")["ips"][0].update(ip_address="10.0.0.2")),
    ("ip: убрать", lambda b, w: _port_of(b, "Gi0/1").update(ips=[])),
    ("открытый порт: добавить", lambda b, w: _port_of(b, "Gi0/2").update(open_ports=[{"protocol_catalog_id": w.http}])),
    ("открытый порт: убрать", lambda b, w: _port_of(b, "Gi0/1").update(open_ports=[])),
    ("подинтерфейс: добавить", lambda b, w: _port_of(b, "Gi0/1")["subinterfaces"].append({"name": "Gi0/1.20", "vlan_id": w.v20})),
    ("подинтерфейс: убрать", lambda b, w: _port_of(b, "Gi0/1").update(subinterfaces=[])),
    ("подинтерфейс: сменить IP", lambda b, w: _port_of(b, "Gi0/1")["subinterfaces"][0]["ips"][0].update(ip_address="10.0.10.2")),
    ("группа: переименовать", lambda b, w: b["groups"][0].update(name="Другое имя")),
    ("группа: сменить VLAN", lambda b, w: b["groups"][0].update(vlan_ids=[w.v10, w.v20])),
    ("группа: вывести порт", lambda b, w: _port_of(b, "Gi0/4").update(group_key=None)),
    ("подключение: изменить описание", lambda b, w: _port_of(b, "Gi0/5")["connection"].update(description="другая линия")),
    ("подключение: отключить", lambda b, w: _port_of(b, "Gi0/5").update(connection=None)),
    ("порт: добавить", lambda b, w: b["interfaces"].append({"name": "Gi0/6"})),
    ("порт: убрать", lambda b, w: b["interfaces"].remove(_port_of(b, "Gi0/2"))),
]


@pytest.fixture()
def nested_world(client) -> tuple[_World, dict]:
    """Устройство в начальном состоянии и ответ сервера на его сохранение."""
    v10 = client.post(f"{API}/resources/vlans", json={"vlan_id": 10, "name": "vlan-10"}).json()["id"]
    v20 = client.post(f"{API}/resources/vlans", json={"vlan_id": 20, "name": "vlan-20"}).json()["id"]
    device = _device(client, "NV-MATRIX")
    assert client.put(f"{API}/devices/{device['id']}/vlans", json={"vlans": [{"vlan_id": v10}, {"vlan_id": v20}]}).status_code == 200
    peer_device = _device(client, "NV-MATRIX-PEER")
    assert client.put(f"{API}/devices/{peer_device['id']}/interfaces", json={"interfaces": [{"name": "Gi0/1"}]}).status_code == 200
    peer_port = client.get(f"{API}/resources/interfaces", params={"physical_device_id": peer_device["id"], "limit": 10}).json()["items"][0]
    connection_types = client.get(f"{API}/resources/connection-types", params={"limit": 1000}).json()["items"]
    world = _World(
        client=client,
        device=device,
        v10=v10,
        v20=v20,
        ssh=_protocol_entry(client, 22, "SSH")["id"],
        http=_protocol_entry(client, 80, "HTTP")["id"],
        peer_port=peer_port,
        connection_type=connection_types[0],
    )
    response = client.put(world.interfaces_url, json=_initial_body(world))
    assert response.status_code == 200, response.text
    return world, response.json()


def test_nested_matrix_resaving_the_same_data_keeps_the_version(nested_world):
    """Повтор тех же данных (как «Сохранить» без правок) версию устройства не двигает — для ВСЕХ видов вложенных данных сразу."""
    world, response = nested_world
    saved = world.version()

    again = world.client.put(world.interfaces_url, json=_resent_body(world, response))
    assert again.status_code == 200, again.text
    assert world.version() == saved


@pytest.mark.parametrize("edit", [case[1] for case in _NESTED_EDITS], ids=[case[0] for case in _NESTED_EDITS])
def test_nested_matrix_a_real_edit_moves_the_version(nested_world, edit):
    """Настоящая правка любого вида вложенных данных двигает версию: устаревшая вкладка получает конфликт, а не затирает правку."""
    world, response = nested_world
    token = world.version()
    body = _resent_body(world, response)
    edit(body, world)

    changed = world.client.put(world.interfaces_url, json=body)
    assert changed.status_code == 200, changed.text
    assert world.version() != token
    _assert_stale(_put_with_token(world.client, "devices", world.device["id"], token, {"system_name": "Устаревшая вкладка"}))


def test_a1_port_vlan_sync_does_not_query_links_per_port(client, sql_log):
    """Привязки VLAN портов читаются одним запросом на устройство: число SELECT из interface_vlans не растёт с числом портов."""
    device, vlans = _device_with_vlans(client, "NV-A1-NPLUS1")
    ports = [{"name": f"Gi0/{n}", "vlan_mode": "trunk", "vlan_ids": [vlans[0]["id"]]} for n in range(1, 25)]
    _put_ports(client, device["id"], ports)

    saved = client.get(f"{API}/resources/interfaces", params={"physical_device_id": device["id"], "limit": 100}).json()["items"]
    resend = [{**port, "id": item["id"]} for port, item in zip(ports, sorted(saved, key=lambda x: x["sort_order"]))]
    sql_log.clear()
    _put_ports(client, device["id"], resend)

    link_selects = [q for q in sql_log if q.lstrip().upper().startswith("SELECT") and "FROM interface_vlans" in q]
    assert len(link_selects) <= 2, f"{len(link_selects)} запросов к interface_vlans на 24 порта — привязки читаются по порту (N+1)"
