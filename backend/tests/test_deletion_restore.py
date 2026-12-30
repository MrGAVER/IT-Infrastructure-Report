"""Восстановление удалённого по снимку (services/deletion_restore.py) и снимки в архиве журнала (services/audit_archive.py).

Запуск: pytest backend/tests/test_deletion_restore.py -v
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from deletion_world import API, RES, WORLDS, create, dump, first_id, rich_device, rich_vm

from app.models import AuditLog, Base
from app.services import sql_batching
from app.services.deletion_plan import summarize
from app.services.audit_archive import ARCHIVE_COLUMNS, AuditArchive
from app.services.deletion_restore import _busy_addresses


def _delete(client, resource: str, item_id: str) -> str:
    """Удаляет запись (resource — путь после /api/v1) и возвращает id записи журнала об удалении."""
    assert client.delete(f"{API}/{resource}/{item_id}").status_code == 200
    items = client.get(f"{API}/audit-log", params={"action": "DELETE"}).json()["items"]
    return next(item["id"] for item in items if item["entity_id"] == item_id and item["has_snapshot"])


def _restore(client, entry_id: str):
    return client.post(f"{API}/audit-log/{entry_id}/restore")


@pytest.mark.parametrize("resource", sorted(WORLDS))
def test_delete_then_restore_returns_the_database_to_the_same_state(client, db_session, resource):
    item_id = WORLDS[resource](client)
    before = dump(db_session)
    entry_id = _delete(client, resource, item_id)

    response = _restore(client, entry_id)

    assert response.status_code == 200, response.text
    after = dump(db_session)
    assert after.keys() == before.keys()
    assert [key for key in before if before[key] != after[key]] == []
    assert _restore(client, entry_id).status_code == 409  # второй раз — запись уже есть


def test_taken_name_refuses_restore_and_changes_nothing(client, db_session):
    stack = create(client, "device-stacks", name="core")
    entry_id = _delete(client, "device-stacks", stack["id"])
    create(client, "device-stacks", name="core")
    before = dump(db_session)

    response = _restore(client, entry_id)

    assert response.status_code == 409 and "заняты" in response.json()["detail"]["message"]
    assert dump(db_session) == before


def test_missing_reference_is_named(client):
    vm_id = rich_vm(client)
    entry_id = _delete(client, "vms", vm_id)
    software = client.get(f"{RES}/software-assets", params={"limit": 200}).json()["items"]
    target = next(item for item in software if item["name"] == "nginx-test")
    assert client.delete(f"{RES}/software-assets/{target['id']}").status_code == 200

    response = _restore(client, entry_id)

    assert response.status_code == 409 and "«nginx-test»" in response.json()["detail"]["message"]


def test_neighbor_port_taken_meanwhile_refuses_restore(client, db_session):
    device_id = rich_device(client)
    neighbor_port = next(p for p in client.get(f"{RES}/interfaces", params={"limit": 200}).json()["items"] if p["name"] == "eth0")
    entry_id = _delete(client, "devices", device_id)
    third = create(client, "interfaces", physical_device_id=neighbor_port["physical_device_id"], name="eth1")
    kind = first_id(client, "connection-types")
    create(client, "connections", source_interface_id=third["id"], destination_interface_id=neighbor_port["id"], connection_type_id=kind)
    before = dump(db_session)

    response = _restore(client, entry_id)

    assert response.status_code == 409, response.text
    assert dump(db_session) == before


def test_archive_keeps_snapshots_in_a_separate_file(client, db_session, tmp_path):
    vm_id = rich_vm(client)
    entry = db_session.get(AuditLog, _delete(client, "vms", vm_id))
    row = [getattr(entry, column.name) for column in ARCHIVE_COLUMNS]

    with AuditArchive(tmp_path, now=datetime(2026, 12, 26, tzinfo=timezone.utc)) as archive:
        archive.write_batch([row])

    assert archive.path is not None and archive.snapshots_path is not None
    assert archive.snapshots_path.name in archive.path.read_text(encoding="utf-8-sig")
    saved = json.loads(archive.snapshots_path.read_text(encoding="utf-8"))
    assert saved["id"] == entry.id and saved["snapshot"]["record"]["name"] == "vm-rich"


def test_ordinary_deletion_can_be_restored_too(client, db_session):
    manufacturer = create(client, "manufacturers", name="Acme")
    before = dump(db_session)

    entry_id = _delete(client, "resources/manufacturers", manufacturer["id"])
    response = _restore(client, entry_id)

    assert response.status_code == 200, response.text
    assert dump(db_session) == before


def test_address_without_owner_is_not_restored(client, db_session):
    vm = create(client, "vms", name="vm-gone")
    address = create(client, "ip-addresses", owner_type="virtual_machine", owner_id=vm["id"], ip_address="10.5.5.5")
    entry_id = _delete(client, "resources/ip-addresses", address["id"])
    assert client.delete(f"{API}/vms/{vm['id']}").status_code == 200
    before = dump(db_session)

    response = _restore(client, entry_id)

    assert response.status_code == 409 and "принадлежали" in response.json()["detail"]["message"]
    assert dump(db_session) == before


def test_restore_warns_about_addresses_taken_meanwhile(client):
    vm_id = rich_vm(client)
    entry_id = _delete(client, "vms", vm_id)
    other = create(client, "vms", name="vm-new")
    create(client, "ip-addresses", owner_type="virtual_machine", owner_id=other["id"], ip_address="10.6.6.6")

    response = _restore(client, entry_id)

    assert response.status_code == 200 and response.json()["busy_addresses"] == ["10.6.6.6"]


def test_audit_summary_keeps_abbreviations():
    entries = [{"label": label, "count": 1} for label in ("Порты", "VLAN устройства", "Установленное ПО (на ВМ)")]
    assert summarize(entries) == "порты: 1; VLAN устройства: 1; установленное ПО: 1"


def test_restore_warns_when_the_system_name_was_taken_meanwhile(client):
    kind = first_id(client, "device-types")
    old = create(client, "devices", device_type_id=kind, serial_number="OLD", system_name="core-sw")
    entry_id = _delete(client, "devices", old["id"])
    create(client, "devices", device_type_id=kind, serial_number="NEW", system_name="core-sw")

    response = _restore(client, entry_id)

    assert response.status_code == 200 and response.json()["duplicate_name"] == "core-sw"
    note = client.get(f"{API}/audit-log", params={"action": "CREATE"}).json()["items"][0]["details"]
    assert "core-sw" in note


def test_busy_addresses_are_checked_beyond_the_first_chunk(client, db_session, monkeypatch):
    monkeypatch.setattr(sql_batching, "IN_CHUNK_SIZE", 2)
    addresses = ["10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.9"]
    table = Base.metadata.tables["ip_addresses"]
    rows = [{"ip_address": address} for address in addresses]
    for number, address in enumerate([*addresses, "10.0.0.9"]):
        db_session.execute(table.insert().values(id=f"ip-{number}", owner_type="interface", owner_id="x", ip_address=address))

    assert _busy_addresses({"ip_addresses": rows}, db_session) == ["10.0.0.9"]
