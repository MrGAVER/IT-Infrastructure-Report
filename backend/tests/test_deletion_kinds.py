"""Каскадное удаление стеков, доменов VLAN, типов устройств, ВМ и контейнеров и перенос зависимых записей.

Запуск: pytest backend/tests/test_deletion_kinds.py -v
"""

from __future__ import annotations

import pytest
from deletion_world import API, RES, WORLDS, create, device, dump, information_system, rich_domain, rich_vm


def _preview(client, resource: str, item_id: str) -> dict:
    response = client.get(f"{API}/{resource}/{item_id}/deletion-preview")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("resource", ["device-stacks", "vlan-domains", "device-types", "vms"])
def test_record_with_nested_data_is_removed_with_its_own_rows_only(client, db_session, resource):
    item_id = WORLDS[resource](client)
    # Прежний путь по-прежнему отказывает там, где есть строки с внешним ключом (у ВМ он сам чистит IP и порты).
    before = dump(db_session)
    plan = _preview(client, resource, item_id)
    assert plan["can_delete"] is True and (plan["delete"] or plan["detach"])

    response = client.delete(f"{API}/{resource}/{item_id}", params={"plan_token": plan["token"]})

    assert response.status_code == 200, response.text
    gone = {table for table, _ in before.keys() - dump(db_session).keys()}
    assert gone.isdisjoint({"physical_devices", "vlans", "software_assets", "protocol_port_catalog", "information_systems"})
    assert client.get(f"{API}/{resource}/{item_id}/deletion-preview").status_code == 404


def test_vlans_of_removed_domain_become_local(client):
    domain_id = rich_domain(client)

    assert client.delete(f"{API}/vlan-domains/{domain_id}").status_code == 200

    vlan = next(v for v in client.get(f"{RES}/vlans", params={"limit": 200}).json()["items"] if v["name"] == "in-domain")
    assert vlan["domain_id"] is None


def test_device_type_in_use_is_not_removed(client):
    owner = device(client, "USED-1")

    plan = _preview(client, "device-types", owner["device_type_id"])
    response = client.delete(f"{API}/device-types/{owner['device_type_id']}")

    assert plan["can_delete"] is False and plan["blockers"][0]["items"] == ["used-1"]
    assert response.status_code == 409 and response.json()["detail"]["code"] == "REFERENCED_BY_OTHER_RECORDS"


def test_vm_with_container_and_system_is_freed_by_moving_and_unbinding(client):
    vm_id = rich_vm(client)
    spare = create(client, "vms", name="vm-spare")
    container = create(client, "containers", name="app", virtual_machine_id=vm_id)
    system = information_system(client, "Портал", {"source_type": "vm", "owner_id": vm_id})
    plan = _preview(client, "vms", vm_id)
    assert {entry["key"] for entry in plan["blockers"]} == {"containers", "is_sources"}
    assert client.delete(f"{API}/vms/{vm_id}").status_code == 409

    moved = client.post(
        f"{API}/vms/{vm_id}/dependents", json={"action": "move", "target_id": spare["id"], "container_ids": [container["id"]]}
    )
    unbound = client.post(f"{API}/vms/{vm_id}/dependents", json={"action": "unbind", "information_system_ids": [system["id"]]})

    assert (moved.status_code, unbound.status_code) == (200, 200), (moved.text, unbound.text)
    assert client.get(f"{RES}/containers/{container['id']}").json()["virtual_machine_id"] == spare["id"]
    assert client.delete(f"{API}/vms/{vm_id}").status_code == 200


def test_system_is_not_moved_to_where_it_already_is(client):
    first, second = create(client, "vms", name="vm-1"), create(client, "vms", name="vm-2")
    sources = [{"source_type": "vm", "owner_id": vm["id"]} for vm in (first, second)]
    system = information_system(client, "Почта", *sources)
    body = {"action": "move", "target_id": second["id"], "information_system_ids": [system["id"]]}

    response = client.post(f"{API}/vms/{first['id']}/dependents", json=body)

    assert response.status_code == 422 and "Почта" in response.json()["detail"]


def test_container_is_removed_after_its_system_is_unbound(client):
    container = create(client, "containers", name="db")
    system = information_system(client, "Склад", {"source_type": "container", "owner_id": container["id"]})
    assert _preview(client, "containers", container["id"])["can_delete"] is False

    body = {"action": "unbind", "information_system_ids": [system["id"]]}
    assert client.post(f"{API}/containers/{container['id']}/dependents", json=body).status_code == 200

    assert client.delete(f"{API}/containers/{container['id']}").status_code == 200
