"""Удаление физического устройства со всеми вложенными данными и предпросмотр (services/device_deletion.py).

GET /devices/{id}/deletion-preview — что удалится, что отвяжется, что мешает; DELETE /devices/{id} — удаление одной транзакцией.
Общий DELETE /resources/devices/{id} по-прежнему отказывает, пока на устройство что-то ссылается (test_deletion_guards.py).
Запуск: pytest backend/tests/test_device_cascade_delete.py -v
"""

from __future__ import annotations

from sqlalchemy import func, select

from app.models import (
    AuditLog,
    Connection,
    CryptoProtectionMeans,
    DeployedSoftware,
    DeviceInterface,
    DeviceStackMember,
    DeviceSubinterface,
    InterfaceGroup,
    InterfaceVLAN,
    IPAddress,
    OpenPort,
    PhysicalDevice,
    PhysicalDeviceVLAN,
    VLANDomain,
    VLANDomainDevice,
)

API = "/api/v1"


def _catalog_entry(client, port: int, protocol_type: str) -> dict:
    existing = client.get(f"{API}/resources/protocol-port-catalog", params={"limit": 1000}).json()["items"]
    match = next((e for e in existing if e["port"] == port and e["protocol_type"] == protocol_type), None)
    return match or client.post(f"{API}/resources/protocol-port-catalog", json={"port": port, "protocol_type": protocol_type}).json()


def _vlan(client, number: int) -> dict:
    r = client.post(f"{API}/resources/vlans", json={"vlan_id": number, "name": f"VLAN {number}"})
    assert r.status_code in (200, 201), r.text
    return r.json()


def _device(client, serial: str, system_name: str | None = None, vlans: tuple[dict, ...] = (), hosts_vms: bool = False) -> dict:
    category_id = client.get(f"{API}/resources/device-categories", params={"limit": 1}).json()["items"][0]["id"]
    dt = client.post(
        f"{API}/resources/device-types", json={"name": f"Тип {serial}", "category_id": category_id, "allows_vm_hosting": hosts_vms}
    ).json()
    for v in vlans:
        client.post(f"{API}/resources/device-type-vlans", json={"device_type_id": dt["id"], "vlan_id": v["id"]})
    body = {"device_type_id": dt["id"], "serial_number": serial, **({"system_name": system_name} if system_name else {})}
    r = client.post(f"{API}/resources/devices", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _ports(client, device_id: str) -> dict[str, dict]:
    items = client.get(f"{API}/resources/interfaces", params={"physical_device_id": device_id, "limit": 1000}).json()["items"]
    return {p["name"]: p for p in items}


def _full_device(client, hosts_vms: bool = False) -> dict:
    """Устройство «srv-del»: порты с IP, открытым портом и VLAN, подинтерфейс, группа портов, подключение к соседу, VLAN устройства, ПО,
    стек и домен VLAN. Возвращает его и соседа."""
    v10, v20 = _vlan(client, 10), _vlan(client, 20)
    ssh = _catalog_entry(client, 22, "SSH")
    dev = _device(client, "SN-DEL-1", "srv-del", vlans=(v10, v20), hosts_vms=hosts_vms)
    neighbor = _device(client, "SN-NB-1", "sw-nb")
    assert client.put(f"{API}/devices/{neighbor['id']}/interfaces", json={"interfaces": [{"name": "Gi0/24"}]}).status_code == 200

    groups = [
        {
            "key": "g1",
            "name": "Серверные",
            "vlan_mode": "access",
            "vlan_ids": [v10["id"]],
            "ips": [{"ip_address": "10.0.0.5", "prefix_length": 24}],
        }
    ]
    interfaces = [
        {
            "name": "Gi0/1",
            "is_management": True,
            "vlan_mode": "access",
            "vlan_ids": [v10["id"]],
            "ips": [{"ip_address": "10.1.1.5", "prefix_length": 24}],
            "open_ports": [{"protocol_catalog_id": ssh["id"], "transport_protocol": "TCP", "description": "админ"}],
        },
        {
            "name": "Gi0/2",
            "vlan_mode": "trunk",
            "all_vlans": True,
            "subinterfaces": [{"name": "Gi0/2.20", "vlan_id": v20["id"], "ips": [{"ip_address": "10.2.0.1", "prefix_length": 24}]}],
        },
        {"name": "Gi0/3", "group_key": "g1"},
    ]
    r = client.put(f"{API}/devices/{dev['id']}/interfaces", json={"interfaces": interfaces, "groups": groups})
    assert r.status_code == 200, r.text
    assert client.put(f"{API}/devices/{dev['id']}/vlans", json={"vlans": [{"vlan_id": v10["id"]}]}).status_code == 200

    asset = client.post(f"{API}/resources/software-assets", json={"name": "Nginx"}).json()
    assert (
        client.post(
            f"{API}/resources/deployed-software",
            json={"owner_type": "physical_device", "owner_id": dev["id"], "software_asset_id": asset["id"]},
        ).status_code
        == 201
    )

    ports = _ports(client, dev["id"])
    conn_type = next(
        x for x in client.get(f"{API}/resources/connection-types", params={"limit": 1000}).json()["items"] if x["name"] == "Витая пара"
    )
    nb_port = _ports(client, neighbor["id"])["Gi0/24"]
    connected = client.post(
        f"{API}/resources/connections",
        json={
            "source_interface_id": ports["Gi0/1"]["id"],
            "destination_interface_id": nb_port["id"],
            "connection_type_id": conn_type["id"],
            "is_active": True,
        },
    )
    assert connected.status_code == 201, connected.text

    stack = client.post(f"{API}/resources/device-stacks", json={"name": "Стек 1"}).json()
    assert (
        client.post(
            f"{API}/resources/device-stack-members", json={"stack_id": stack["id"], "physical_device_id": dev["id"], "position": 1}
        ).status_code
        == 201
    )
    domain = client.post(f"{API}/resources/vlan-domains", json={"name": "Домен 1", "source_device_id": dev["id"]})
    assert domain.status_code == 201, domain.text
    assert (
        client.post(
            f"{API}/resources/vlan-domain-devices", json={"domain_id": domain.json()["id"], "physical_device_id": dev["id"]}
        ).status_code
        == 201
    )
    crypto = client.post(f"{API}/resources/crypto-protection-means", json={"name": "СКЗИ-1", "physical_device_id": dev["id"]})
    assert crypto.status_code == 201, crypto.text
    return {"device": dev, "neighbor": neighbor, "neighbor_port": nb_port, "domain": domain.json(), "crypto": crypto.json(), "stack": stack}


def _count(db_session, model) -> int:
    return db_session.scalar(select(func.count()).select_from(model))


def _by_key(entries: list[dict]) -> dict[str, dict]:
    return {e["key"]: e for e in entries}


def test_preview_lists_what_will_be_deleted_detached_and_nothing_blocks(client):
    world = _full_device(client)

    r = client.get(f"{API}/devices/{world['device']['id']}/deletion-preview")

    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["can_delete"] is True and plan["blockers"] == []
    assert plan["device"]["label"] == "srv-del"
    deleted = _by_key(plan["delete"])
    assert deleted["ports"]["count"] == 3 and set(deleted["ports"]["items"]) == {"Gi0/1", "Gi0/2", "Gi0/3"}
    assert deleted["subinterfaces"]["items"] == ["Gi0/2.20"]
    assert "10.1.1.5/24" in deleted["ips"]["items"] and "10.2.0.1/24" in deleted["ips"]["items"]
    assert deleted["open_ports"]["count"] == 1
    assert deleted["groups"]["items"] == ["Серверные"]
    assert deleted["connections"]["items"] == ["Gi0/1 → sw-nb (Gi0/24)"]
    assert deleted["device_vlans"]["count"] == 1 and deleted["software"]["count"] == 1
    assert deleted["stack"]["items"] == ["Стек 1"] and deleted["vlan_domains"]["items"] == ["Домен 1"]
    detached = _by_key(plan["detach"])
    assert detached["domain_sources"]["items"] == ["Домен 1"] and detached["crypto_means"]["items"] == ["СКЗИ-1"]


def test_preview_is_read_only(client, db_session):
    world = _full_device(client)
    before = (_count(db_session, DeviceInterface), _count(db_session, Connection), _count(db_session, PhysicalDevice))

    client.get(f"{API}/devices/{world['device']['id']}/deletion-preview")

    assert (_count(db_session, DeviceInterface), _count(db_session, Connection), _count(db_session, PhysicalDevice)) == before


def test_preview_caps_listed_names_but_keeps_the_real_count(client):
    dev = _device(client, "SN-48", "sw-48")
    assert (
        client.put(f"{API}/devices/{dev['id']}/interfaces", json={"interfaces": [{"name": f"Gi0/{n}"} for n in range(1, 49)]}).status_code
        == 200
    )

    ports = _by_key(client.get(f"{API}/devices/{dev['id']}/deletion-preview").json()["delete"])["ports"]

    assert ports["count"] == 48 and len(ports["items"]) == 10


def test_delete_removes_the_device_with_everything_nested(client, db_session):
    world = _full_device(client)
    device_id = world["device"]["id"]

    r = client.delete(f"{API}/devices/{device_id}")

    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert db_session.get(PhysicalDevice, device_id) is None
    own = {
        DeviceInterface: DeviceInterface.physical_device_id,
        InterfaceGroup: InterfaceGroup.physical_device_id,
        PhysicalDeviceVLAN: PhysicalDeviceVLAN.physical_device_id,
        VLANDomainDevice: VLANDomainDevice.physical_device_id,
        DeviceStackMember: DeviceStackMember.physical_device_id,
    }
    for model, column in own.items():
        assert db_session.scalar(select(func.count()).select_from(model).where(column == device_id)) == 0, model.__name__
    assert _count(db_session, Connection) == 0
    assert _count(db_session, InterfaceVLAN) == 0
    assert _count(db_session, DeviceSubinterface) == 0
    assert _count(db_session, IPAddress) == 0
    assert _count(db_session, OpenPort) == 0
    assert _count(db_session, DeployedSoftware) == 0


def test_delete_keeps_neighbors_and_detaches_references(client, db_session):
    world = _full_device(client)

    assert client.delete(f"{API}/devices/{world['device']['id']}").status_code == 200

    db_session.expire_all()
    assert db_session.get(PhysicalDevice, world["neighbor"]["id"]) is not None
    assert db_session.get(DeviceInterface, world["neighbor_port"]["id"]) is not None  # порт соседа свободен, но остался
    assert db_session.get(VLANDomain, world["domain"]["id"]).source_device_id is None
    assert db_session.get(CryptoProtectionMeans, world["crypto"]["id"]).physical_device_id is None


def test_delete_is_written_to_the_audit_log_with_what_went_with_it(client, db_session):
    world = _full_device(client)

    client.delete(f"{API}/devices/{world['device']['id']}")

    entry = db_session.scalars(select(AuditLog).where(AuditLog.entity_type == "devices", AuditLog.action == "DELETE")).all()[-1]
    assert "srv-del" in entry.details and "порты: 3" in entry.details


def test_virtual_machine_on_the_device_blocks_deletion_and_nothing_is_changed(client, db_session):
    world = _full_device(client, hosts_vms=True)
    device_id = world["device"]["id"]
    created = client.post(f"{API}/resources/vms", json={"name": "vm-on-srv", "physical_device_id": device_id})
    assert created.status_code == 201, created.text

    plan = client.get(f"{API}/devices/{device_id}/deletion-preview").json()
    r = client.delete(f"{API}/devices/{device_id}")

    assert plan["can_delete"] is False and _by_key(plan["blockers"])["vms"]["items"] == ["vm-on-srv"]
    assert r.status_code == 409 and r.json()["detail"]["code"] == "REFERENCED_BY_OTHER_RECORDS"
    assert "Виртуальные машины на устройстве: 1" in r.json()["detail"]["message"]
    db_session.expire_all()
    assert db_session.get(PhysicalDevice, device_id) is not None
    assert len(_ports(client, device_id)) == 3 and _count(db_session, Connection) == 1


def test_device_placed_in_an_information_system_blocks_deletion(client):
    dev = _device(client, "SN-IS-1", "srv-is")
    system = client.post(f"{API}/resources/information-systems", json={"name": "ИС Учёт"}).json()
    placed = client.put(
        f"{API}/resources/information-systems/{system['id']}/details",
        json={"sources": [{"source_type": "device", "owner_id": dev["id"]}]},
    )
    assert placed.status_code == 200, placed.text

    plan = client.get(f"{API}/devices/{dev['id']}/deletion-preview").json()

    assert plan["can_delete"] is False and _by_key(plan["blockers"])["is_sources"]["items"] == ["ИС Учёт"]
    assert client.delete(f"{API}/devices/{dev['id']}").status_code == 409


def test_device_without_nested_data_is_deleted(client, db_session):
    dev = _device(client, "SN-EMPTY", "srv-empty")

    plan = client.get(f"{API}/devices/{dev['id']}/deletion-preview").json()
    r = client.delete(f"{API}/devices/{dev['id']}")

    assert plan["delete"] == [] and plan["can_delete"] is True
    assert r.status_code == 200 and db_session.get(PhysicalDevice, dev["id"]) is None


def test_unknown_device_is_404_for_preview_and_delete(client):
    assert client.get(f"{API}/devices/no-such/deletion-preview").status_code == 404
    assert client.delete(f"{API}/devices/no-such").status_code == 404


def test_generic_delete_still_refuses_a_device_with_nested_data(client):
    """Общий путь удаления не менялся: каскад — только через предпросмотр и DELETE /devices/{id}."""
    world = _full_device(client)
    assert client.delete(f"{API}/resources/devices/{world['device']['id']}").status_code == 409


def test_unknown_reference_found_at_the_last_check_rolls_everything_back(client, db_session, monkeypatch):
    """Страховка assert_deletable(): если появилась ссылка, которой нет в плане, удаление отклоняется, а уже сделанное откатывается."""
    from fastapi import HTTPException

    from app.services import device_deletion

    world = _full_device(client)
    device_id = world["device"]["id"]

    def _refuse(*_args):
        raise HTTPException(409, "ссылка, о которой план не знал")

    monkeypatch.setattr(device_deletion, "assert_deletable", _refuse)

    r = client.delete(f"{API}/devices/{device_id}")

    assert r.status_code == 409
    db_session.expire_all()
    assert db_session.get(PhysicalDevice, device_id) is not None
    assert len(_ports(client, device_id)) == 3
    assert _count(db_session, Connection) == 1 and _count(db_session, InterfaceVLAN) > 0 and _count(db_session, DeployedSoftware) == 1
    assert db_session.scalar(select(func.count()).select_from(InterfaceGroup).where(InterfaceGroup.physical_device_id == device_id)) == 1
