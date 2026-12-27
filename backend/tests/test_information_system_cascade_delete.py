"""Удаление информационной системы с вложенными данными и предпросмотр (services/information_system_deletion.py).

Запуск: pytest backend/tests/test_information_system_cascade_delete.py -v
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy import func, select

from app.models import (
    AuditLog,
    Base,
    Department,
    InformationSystem,
    InformationSystemSource,
    IPAddress,
    ISDepartment,
    ISPlacementAsset,
    ISProtocol,
    PhysicalDevice,
    VirtualMachine,
)
from app.services import cascade_delete, information_system_deletion as service

API = "/api/v1"
RES = f"{API}/resources"


def _create(client, resource: str, body: dict) -> dict:
    response = client.post(f"{RES}/{resource}", json=body)
    assert response.status_code in (200, 201), response.text
    return response.json()


def _count(db_session, model) -> int:
    db_session.expire_all()
    return db_session.scalar(select(func.count()).select_from(model))


def _device(client) -> dict:
    category = client.get(f"{RES}/device-categories", params={"limit": 1}).json()["items"][0]["id"]
    device_type = _create(client, "device-types", {"name": "Сервер ИС", "category_id": category})
    return _create(client, "devices", {"device_type_id": device_type["id"], "serial_number": "SN-IS", "system_name": "srv-is"})


def _full_system(client) -> dict:
    """ИС с подразделением, протоколом, тремя размещениями (устройство, ВМ, адрес вручную) и позицией справочника."""
    system = _create(client, "information-systems", {"name": "СЭД"})
    department = _create(client, "departments", {"name": "Бухгалтерия"})
    protocol = _create(client, "protocol-port-catalog", {"port": 8443, "protocol_type": "HTTPS-SED"})
    asset = _create(client, "placement-assets", {"name": "Балансировщик"})
    device = _device(client)
    vm = _create(client, "vms", {"name": "vm-sed"})
    details = {
        "departments": [{"department_id": department["id"]}],
        "protocols": [{"protocol_catalog_id": protocol["id"]}],
        "placement_assets": [{"placement_asset_id": asset["id"]}],
        "sources": [
            {"source_type": "device", "owner_id": device["id"]},
            {"source_type": "vm", "owner_id": vm["id"]},
            {"source_type": "manual", "purpose": "Шлюз", "ips": [{"ip_address": "10.9.9.1"}]},
        ],
    }
    response = client.put(f"{RES}/information-systems/{system['id']}/details", json=details)
    assert response.status_code == 200, response.text
    return {"system": system, "device": device, "vm": vm}


def test_preview_lists_removed_and_kept_records_without_changes(client, db_session):
    system = _full_system(client)["system"]

    plan = client.get(f"{API}/information-systems/{system['id']}/deletion-preview").json()

    removed = {entry["key"]: entry for entry in plan["delete"]}
    assert {key: entry["count"] for key, entry in removed.items()} == {
        "departments": 1,
        "protocols": 1,
        "sources": 3,
        "source_ips": 1,
        "placement_assets": 1,
    }
    assert removed["sources"]["items"] == ["ВМ «vm-sed»", "Вручную: Шлюз", "Устройство «srv-is»"]
    assert {entry["key"]: entry["items"] for entry in plan["detach"]} == {"devices": ["srv-is"], "vms": ["vm-sed"]}
    assert _count(db_session, InformationSystemSource) == 3


def test_delete_removes_owned_rows_and_keeps_independent_records(client, db_session):
    data = _full_system(client)
    system_id = data["system"]["id"]

    independent = (PhysicalDevice, VirtualMachine, Department)
    before = {model: _count(db_session, model) for model in independent}

    response = client.delete(f"{API}/information-systems/{system_id}")

    assert response.status_code == 200, response.text
    for model in (InformationSystem, InformationSystemSource, ISDepartment, ISProtocol, ISPlacementAsset, IPAddress):
        assert _count(db_session, model) == 0, model.__name__
    assert {model: _count(db_session, model) for model in independent} == before
    entry = db_session.scalars(select(AuditLog).where(AuditLog.entity_id == system_id, AuditLog.action == "DELETE")).one()
    assert "СЭД" in entry.details and "размещения и источники данных: 3" in entry.details
    # Размещение исчезло — устройство больше ничем не занято.
    assert client.get(f"{API}/devices/{data['device']['id']}/deletion-preview").json()["can_delete"] is True


def test_empty_system_and_unknown_id(client):
    system = _create(client, "information-systems", {"name": "Пустая"})
    url = f"{API}/information-systems/{system['id']}"

    plan = client.get(f"{url}/deletion-preview").json()
    assert (plan["delete"], plan["detach"]) == ([], [])
    assert plan["system"] == {"id": system["id"], "name": "Пустая"}
    assert client.delete(url).status_code == 200
    assert client.delete(url).status_code == 404
    assert client.get(f"{url}/deletion-preview").status_code == 404


def test_failure_rolls_back_everything(client, db_session, monkeypatch):
    system_id = _full_system(client)["system"]["id"]

    def refuse(*_args):
        raise HTTPException(409, "неизвестная ссылка")

    monkeypatch.setattr(cascade_delete, "assert_deletable", refuse)

    assert client.delete(f"{API}/information-systems/{system_id}").status_code == 409
    assert _count(db_session, InformationSystem) == 1
    assert _count(db_session, InformationSystemSource) == 3
    assert _count(db_session, ISProtocol) == 1
    assert _count(db_session, IPAddress) == 1


def test_every_table_referencing_systems_is_handled():
    """Новая таблица с FK на ИС должна попасть в удаление: иначе оно ответит 409, и пользователь не сможет удалить ИС."""
    referencing = {
        table.name
        for table in Base.metadata.tables.values()
        for key in table.foreign_keys
        if key.column.table.name == InformationSystem.__tablename__
    }
    handled = {model.__tablename__ for _, model in service._LINKED_TABLE_SPECS} | {InformationSystemSource.__tablename__}
    assert referencing == handled
