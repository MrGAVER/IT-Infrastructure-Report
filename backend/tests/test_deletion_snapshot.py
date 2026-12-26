"""Отпечаток предпросмотра и снимок удалённого в журнале аудита (services/deletion_snapshot.py).

Запуск: pytest backend/tests/test_deletion_snapshot.py -v
"""

from __future__ import annotations

import json

from sqlalchemy import select

from app.models import AuditLog, Base

API = "/api/v1"
RES = f"{API}/resources"


def _create(client, resource: str, body: dict) -> dict:
    response = client.post(f"{RES}/{resource}", json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _device(client, serial: str) -> dict:
    category = client.get(f"{RES}/device-categories", params={"limit": 1}).json()["items"][0]["id"]
    device_type = _create(client, "device-types", {"name": f"Тип {serial}", "category_id": category})
    return _create(client, "devices", {"device_type_id": device_type["id"], "serial_number": serial, "system_name": serial.lower()})


def _rich_device(client) -> dict:
    """Устройство с портом, IP и открытым портом, VLAN, подключением к соседу, стеком и доменом VLAN, источником которого оно является."""
    device, neighbor = _device(client, "SN-A"), _device(client, "SN-B")
    vlan = _create(client, "vlans", {"vlan_id": 77, "name": "users"})
    protocol = _create(client, "protocol-port-catalog", {"port": 2222, "protocol_type": "SSH-test"})
    _create(client, "device-vlans", {"physical_device_id": device["id"], "vlan_id": vlan["id"]})
    port = {
        "name": "Gi0/1",
        "vlan_ids": [vlan["id"]],
        "ips": [{"ip_address": "10.7.7.1", "prefix_length": 24}],
        "open_ports": [{"protocol_catalog_id": protocol["id"]}],
    }
    response = client.put(f"{API}/devices/{device['id']}/interfaces", json={"interfaces": [port]})
    assert response.status_code == 200, response.text
    own = _create(client, "interfaces", {"physical_device_id": neighbor["id"], "name": "eth0"})
    ports = client.get(f"{RES}/interfaces", params={"physical_device_id": device["id"]}).json()["items"]
    kind = client.get(f"{RES}/connection-types", params={"limit": 1}).json()["items"][0]["id"]
    link = {"source_interface_id": ports[0]["id"], "destination_interface_id": own["id"], "connection_type_id": kind}
    _create(client, "connections", link)
    stack = _create(client, "device-stacks", {"name": "stack-1"})
    _create(client, "device-stack-members", {"stack_id": stack["id"], "physical_device_id": device["id"]})
    _create(client, "vlan-domains", {"name": "dom-src", "source_device_id": device["id"]})
    return device


def _system(client) -> dict:
    system = _create(client, "information-systems", {"name": "CRM"})
    department = _create(client, "departments", {"name": "Отдел продаж"})
    details = {
        "departments": [{"department_id": department["id"]}],
        "sources": [{"source_type": "manual", "ips": [{"ip_address": "10.8.8.8"}]}],
    }
    assert client.put(f"{RES}/information-systems/{system['id']}/details", json=details).status_code == 200
    return system


def _row_ids(db_session) -> set[tuple[str, str]]:
    db_session.expire_all()
    return {
        (table.name, row_id)
        for table in Base.metadata.sorted_tables
        if table.name != "audit_log" and "id" in table.c
        for row_id in db_session.scalars(select(table.c.id))
    }


def _snapshot(db_session, entity_id: str) -> dict:
    query = select(AuditLog.snapshot).where(AuditLog.entity_id == entity_id, AuditLog.action == "DELETE")
    return json.loads(db_session.scalar(query))


def test_snapshot_holds_every_row_that_disappeared(client, db_session):
    for url in (f"{API}/devices/{_rich_device(client)['id']}", f"{API}/information-systems/{_system(client)['id']}"):
        before = _row_ids(db_session)
        token = client.get(f"{url}/deletion-preview").json()["token"]

        response = client.delete(url, params={"plan_token": token})

        assert response.status_code == 200, response.text
        data = _snapshot(db_session, response.json()["id"])
        saved = {(table, row["id"]) for table, rows in data["removed"].items() for row in rows}
        saved.add((data["table"], data["record"]["id"]))
        gone = before - _row_ids(db_session)
        assert gone - saved == set(), "исчезло из базы, но не попало в снимок"
        assert saved - gone == set(), "в снимке есть то, что не удалялось"


def test_snapshot_is_readable_without_database(client, db_session):
    system = _system(client)
    client.delete(f"{API}/information-systems/{system['id']}")

    data = _snapshot(db_session, system["id"])

    department_id = data["removed"]["information_system_departments"][0]["department_id"]
    assert data["names"][department_id] == "Отдел продаж"
    assert [ip["ip_address"] for ip in data["removed"]["ip_addresses"]] == ["10.8.8.8"]


def test_change_after_preview_blocks_deletion_until_preview_is_repeated(client):
    device = _rich_device(client)
    url = f"{API}/devices/{device['id']}"
    token = client.get(f"{url}/deletion-preview").json()["token"]
    # Правка, которая не трогает ни устройство, ни его updated_at: новый домен VLAN назначил его источником.
    _create(client, "vlan-domains", {"name": "dom-late", "source_device_id": device["id"]})

    stale = client.delete(url, params={"plan_token": token})

    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "STALE_RECORD"
    fresh = client.get(f"{url}/deletion-preview").json()["token"]
    assert client.delete(url, params={"plan_token": fresh}).status_code == 200


def test_snapshot_is_downloaded_separately_from_the_log_page(client):
    system = _system(client)
    client.delete(f"{API}/information-systems/{system['id']}")

    items = client.get(f"{API}/audit-log", params={"action": "DELETE"}).json()["items"]
    entry = next(item for item in items if item["entity_id"] == system["id"])

    assert entry["has_snapshot"] is True and "snapshot" not in entry
    assert client.get(f"{API}/audit-log/{entry['id']}/snapshot").json()["record"]["name"] == "CRM"
    assert client.get(f"{API}/audit-log/missing/snapshot").status_code == 404
    listed = client.get(f"{RES}/audit-log").json()["items"]
    assert all("snapshot" not in item for item in listed)
