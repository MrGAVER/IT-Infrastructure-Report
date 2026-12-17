"""VLAN с тем же номером, что уже есть вне домена, в домене создаётся и назначается как обычный.

Проверка гипотезы «новый VLAN не создаётся в домене, если такой номер уже есть не в домене»: уникальность — (domain_id, vlan_id), локальный
VLAN ей не мешает, ни при создании, ни при синхронизации домена. Запуск: pytest backend/tests/test_vlan_domain_same_number_as_local.py -v
"""

from __future__ import annotations

API = "/api/v1"


def _device(client, serial: str, name: str) -> dict:
    category_id = client.get(f"{API}/resources/device-categories", params={"limit": 1}).json()["items"][0]["id"]
    dt = client.post(f"{API}/resources/device-types", json={"name": f"Тип {serial}", "category_id": category_id}).json()
    r = client.post(f"{API}/resources/devices", json={"device_type_id": dt["id"], "serial_number": serial, "system_name": name})
    assert r.status_code == 201, r.text
    return r.json()


def _vlan(client, number: int, name: str, domain_id: str | None = None):
    return client.post(f"{API}/resources/vlans", json={"vlan_id": number, "name": name, "domain_id": domain_id})


def _assigned_vlan_ids(client, device_id: str) -> set[str]:
    items = client.get(f"{API}/resources/device-vlans", params={"physical_device_id": device_id, "limit": 100}).json()["items"]
    return {i["vlan_id"] for i in items}


def _domain_with_source_and_member(client) -> tuple[dict, dict, dict]:
    source, member = _device(client, "SN-SRC", "src"), _device(client, "SN-MEM", "member")
    domain = client.post(f"{API}/resources/vlan-domains", json={"name": "Домен", "source_device_id": source["id"]}).json()
    assert client.post(f"{API}/vlan-domains/{domain['id']}/members", json={"physical_device_id": member["id"]}).status_code == 200
    return domain, source, member


def test_domain_vlan_is_created_next_to_a_local_vlan_with_the_same_number(client):
    local = _vlan(client, 10, "локальный")
    domain = client.post(f"{API}/resources/vlan-domains", json={"name": "Домен"}).json()

    created = _vlan(client, 10, "в домене", domain["id"])

    assert local.status_code == 201 and created.status_code == 201, created.text
    groups = {g["vlan_id"]: g for g in client.get(f"{API}/vlan-dashboard").json()["items"]}
    assert sorted(d["domain_name"] for d in groups[10]["definitions"]) == ["Домен", "Локальный VLAN"]


def test_new_domain_vlan_reaches_every_domain_device_even_if_a_local_one_is_assigned(client):
    domain, source, member = _domain_with_source_and_member(client)
    local = _vlan(client, 10, "локальный").json()
    assert client.put(f"{API}/devices/{source['id']}/vlans", json={"vlans": [{"vlan_id": local["id"]}]}).status_code == 200

    created = _vlan(client, 10, "в домене", domain["id"]).json()

    assert created["id"] in _assigned_vlan_ids(client, source["id"])
    assert _assigned_vlan_ids(client, member["id"]) == {created["id"]}
    assert local["id"] in _assigned_vlan_ids(client, source["id"])  # локальный VLAN источника остался


def test_domain_sync_creates_the_definition_although_a_local_vlan_has_that_number(client):
    domain, source, member = _domain_with_source_and_member(client)
    local = _vlan(client, 20, "локальный на источнике").json()
    assert client.put(f"{API}/devices/{source['id']}/vlans", json={"vlans": [{"vlan_id": local["id"]}]}).status_code == 200

    result = client.post(f"{API}/vlan-domains/{domain['id']}/sync", json={}).json()

    assert result["created_definitions"] == 1 and result["assigned"] == 1
    domain_vlans = [
        v for v in client.get(f"{API}/resources/vlans", params={"limit": 100}).json()["items"] if v["domain_id"] == domain["id"]
    ]
    assert [v["vlan_id"] for v in domain_vlans] == [20]
    assert _assigned_vlan_ids(client, member["id"]) == {domain_vlans[0]["id"]}


def test_two_vlans_with_one_number_in_the_same_domain_are_still_rejected(client):
    domain = client.post(f"{API}/resources/vlan-domains", json={"name": "Домен"}).json()
    assert _vlan(client, 30, "первый", domain["id"]).status_code == 201

    assert _vlan(client, 30, "второй", domain["id"]).status_code == 409
