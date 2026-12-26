"""Отпечаток предпросмотра и снимок удалённого в журнале аудита (services/deletion_snapshot.py).

Запуск: pytest backend/tests/test_deletion_snapshot.py -v
"""

from __future__ import annotations

import pytest
from deletion_world import API, RES, WORLDS, create as _create, rich_device as _rich_device, rich_system as _rich_system
from sqlalchemy import select

from app.models import AuditLog, Base
from app.services.deletion_snapshot import load_snapshot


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
    return load_snapshot(db_session.scalar(query))


@pytest.mark.parametrize("resource", sorted(WORLDS))
def test_snapshot_holds_every_row_that_disappeared(client, db_session, resource):
    url = f"{API}/{resource}/{WORLDS[resource](client)}"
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
    system_id = _rich_system(client)
    client.delete(f"{API}/information-systems/{system_id}")

    data = _snapshot(db_session, system_id)

    department_id = data["removed"]["information_system_departments"][0]["department_id"]
    assert data["names"][department_id] == "Отдел продаж"
    assert [ip["ip_address"] for ip in data["removed"]["ip_addresses"]] == ["10.8.8.8"]


def test_change_after_preview_blocks_deletion_until_preview_is_repeated(client):
    device_id = _rich_device(client)
    url = f"{API}/devices/{device_id}"
    token = client.get(f"{url}/deletion-preview").json()["token"]
    # Правка, которая не трогает ни устройство, ни его updated_at: новый домен VLAN назначил его источником.
    _create(client, "vlan-domains", name="dom-late", source_device_id=device_id)

    stale = client.delete(url, params={"plan_token": token})

    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "STALE_RECORD"
    fresh = client.get(f"{url}/deletion-preview").json()["token"]
    assert client.delete(url, params={"plan_token": fresh}).status_code == 200


def test_snapshot_is_downloaded_separately_from_the_log_page(client):
    system_id = _rich_system(client)
    client.delete(f"{API}/information-systems/{system_id}")

    items = client.get(f"{API}/audit-log", params={"action": "DELETE"}).json()["items"]
    entry = next(item for item in items if item["entity_id"] == system_id)

    assert entry["has_snapshot"] is True and "snapshot" not in entry
    assert client.get(f"{API}/audit-log/{entry['id']}/snapshot").json()["record"]["name"] == "CRM"
    assert client.get(f"{API}/audit-log/missing/snapshot").status_code == 404
    listed = client.get(f"{RES}/audit-log").json()["items"]
    assert all("snapshot" not in item for item in listed)
