"""Записи с вложенными данными для тестов каскадного удаления и восстановления. world(client, вид) → (ресурс API, id)."""

from __future__ import annotations

from sqlalchemy import select

from app.models import Base

API = "/api/v1"
RES = f"{API}/resources"


def create(client, resource: str, **body) -> dict:
    response = client.post(f"{RES}/{resource}", json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


def first_id(client, resource: str) -> str:
    return client.get(f"{RES}/{resource}", params={"limit": 1}).json()["items"][0]["id"]


def device_type(client, name: str) -> dict:
    return create(client, "device-types", name=name, category_id=first_id(client, "device-categories"))


def device(client, serial: str) -> dict:
    kind = device_type(client, f"Тип {serial}")
    return create(client, "devices", device_type_id=kind["id"], serial_number=serial, system_name=serial.lower())


def information_system(client, name: str, *sources: dict) -> dict:
    system = create(client, "information-systems", name=name)
    response = client.put(f"{RES}/information-systems/{system['id']}/details", json={"sources": list(sources)})
    assert response.status_code == 200, response.text
    return system


def rich_device(client) -> str:
    """Порт с IP и открытым портом, VLAN, подключение к соседу, членство в стеке, источник домена VLAN."""
    main, neighbor = device(client, "SN-A"), device(client, "SN-B")
    vlan = create(client, "vlans", vlan_id=77, name="users")
    protocol = create(client, "protocol-port-catalog", port=2222, protocol_type="SSH-test")
    create(client, "device-vlans", physical_device_id=main["id"], vlan_id=vlan["id"])
    port = {
        "name": "Gi0/1",
        "vlan_ids": [vlan["id"]],
        "ips": [{"ip_address": "10.7.7.1", "prefix_length": 24}],
        "open_ports": [{"protocol_catalog_id": protocol["id"]}],
    }
    response = client.put(f"{API}/devices/{main['id']}/interfaces", json={"interfaces": [port]})
    assert response.status_code == 200, response.text
    other = create(client, "interfaces", physical_device_id=neighbor["id"], name="eth0")
    own = client.get(f"{RES}/interfaces", params={"physical_device_id": main["id"]}).json()["items"][0]
    kind = first_id(client, "connection-types")
    create(client, "connections", source_interface_id=own["id"], destination_interface_id=other["id"], connection_type_id=kind)
    stack = create(client, "device-stacks", name="stack-dev")
    create(client, "device-stack-members", stack_id=stack["id"], physical_device_id=main["id"])
    create(client, "vlan-domains", name="dom-src", source_device_id=main["id"])
    return main["id"]


def rich_system(client) -> str:
    department = create(client, "departments", name="Отдел продаж")
    system = create(client, "information-systems", name="CRM")
    details = {
        "departments": [{"department_id": department["id"]}],
        "sources": [{"source_type": "manual", "ips": [{"ip_address": "10.8.8.8"}]}],
    }
    assert client.put(f"{RES}/information-systems/{system['id']}/details", json=details).status_code == 200
    return system["id"]


def rich_stack(client) -> str:
    stack = create(client, "device-stacks", name="stack-1")
    for serial in ("ST-1", "ST-2"):
        create(client, "device-stack-members", stack_id=stack["id"], physical_device_id=device(client, serial)["id"])
    vlan = create(client, "vlans", vlan_id=31, name="stack-vlan")
    body = {"ip_address": "10.31.0.1", "prefix_length": 24, "is_management": False}
    response = client.put(f"{API}/device-stacks/{stack['id']}/vlans/{vlan['id']}", json=body)
    assert response.status_code == 200, response.text
    return stack["id"]


def rich_domain(client) -> str:
    domain = create(client, "vlan-domains", name="dom-1")
    create(client, "vlan-domain-devices", domain_id=domain["id"], physical_device_id=device(client, "DM-1")["id"])
    create(client, "vlans", vlan_id=41, name="in-domain", domain_id=domain["id"])
    return domain["id"]


def rich_device_type(client) -> str:
    kind = device_type(client, "Тип с VLAN")
    create(client, "device-type-vlans", device_type_id=kind["id"], vlan_id=create(client, "vlans", vlan_id=51, name="typed")["id"])
    return kind["id"]


def rich_vm(client) -> str:
    vm = create(client, "vms", name="vm-rich")
    protocol = create(client, "protocol-port-catalog", port=9443, protocol_type="HTTPS-test")
    software = create(client, "software-assets", name="nginx-test")
    create(client, "ip-addresses", owner_type="virtual_machine", owner_id=vm["id"], ip_address="10.6.6.6")
    create(client, "open-ports", owner_type="virtual_machine", owner_id=vm["id"], protocol_catalog_id=protocol["id"])
    create(client, "deployed-software", owner_type="virtual_machine", owner_id=vm["id"], software_asset_id=software["id"])
    return vm["id"]


WORLDS = {
    "devices": rich_device,
    "information-systems": rich_system,
    "device-stacks": rich_stack,
    "vlan-domains": rich_domain,
    "device-types": rich_device_type,
    "vms": rich_vm,
}


def dump(db_session) -> dict[tuple[str, str], dict]:
    """Все строки базы, кроме журнала аудита и отметок времени изменения: (таблица, id) → значения."""
    db_session.expire_all()
    return {
        (table.name, row["id"]): {key: value for key, value in row.items() if key != "updated_at"}
        for table in Base.metadata.sorted_tables
        if table.name != "audit_log" and "id" in table.c
        for row in db_session.execute(select(table)).mappings()
    }
