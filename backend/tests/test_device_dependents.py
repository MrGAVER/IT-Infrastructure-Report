"""Групповой перенос на другое устройство и отвязка ВМ, контейнеров и размещений ИС (services/device_dependents.py).

POST /devices/{id}/dependents: action=move переносит выбранное на другое устройство, action=unbind отвязывает. Записи остаются в реестре;
отвязанные попадают в проверку данных и в «Готовность отчёта». Запуск: pytest backend/tests/test_device_dependents.py -v
"""

from __future__ import annotations

from sqlalchemy import func, select

from app.models import AuditLog, Container, InformationSystem, InformationSystemSource, VirtualMachine

API = "/api/v1"
READINESS = f"{API}/integrity/consistency/readiness"


def _device(client, serial: str, system_name: str, hosts_vms: bool = True) -> dict:
    category_id = client.get(f"{API}/resources/device-categories", params={"limit": 1}).json()["items"][0]["id"]
    dt = client.post(
        f"{API}/resources/device-types", json={"name": f"Тип {serial}", "category_id": category_id, "allows_vm_hosting": hosts_vms}
    ).json()
    r = client.post(f"{API}/resources/devices", json={"device_type_id": dt["id"], "serial_number": serial, "system_name": system_name})
    assert r.status_code == 201, r.text
    return r.json()


def _world(client) -> dict:
    """Хост «srv-a» с двумя ВМ, контейнером и двумя ИС; «srv-b» — другой сервер; «sw-c» — устройство, не принимающее ВМ."""
    host, other, switch = (
        _device(client, "SN-A", "srv-a"),
        _device(client, "SN-B", "srv-b"),
        _device(client, "SN-C", "sw-c", hosts_vms=False),
    )
    vms = [client.post(f"{API}/resources/vms", json={"name": f"vm-{n}", "physical_device_id": host["id"]}).json() for n in (1, 2)]
    container = client.post(f"{API}/resources/containers", json={"name": "ct-1", "physical_device_id": host["id"]})
    assert container.status_code == 201, container.text
    systems = [client.post(f"{API}/resources/information-systems", json={"name": f"ИС {n}"}).json() for n in (1, 2)]
    for system in systems:
        placed = client.put(
            f"{API}/resources/information-systems/{system['id']}/details",
            json={"sources": [{"source_type": "device", "owner_id": host["id"]}]},
        )
        assert placed.status_code == 200, placed.text
    return {"host": host, "other": other, "switch": switch, "vms": vms, "container": container.json(), "systems": systems}


def _body(world: dict, action: str, **extra) -> dict:
    return {
        "action": action,
        "vm_ids": [v["id"] for v in world["vms"]],
        "container_ids": [world["container"]["id"]],
        "information_system_ids": [s["id"] for s in world["systems"]],
        **extra,
    }


def _post(client, world: dict, body: dict):
    return client.post(f"{API}/devices/{world['host']['id']}/dependents", json=body)


def _sheet(client, number: int) -> dict:
    return next(s for s in client.get(READINESS).json()["sheets"] if s["sheet"] == number)


def test_preview_blockers_carry_ids_of_every_record(client):
    world = _world(client)

    blockers = {b["key"]: b for b in client.get(f"{API}/devices/{world['host']['id']}/deletion-preview").json()["blockers"]}

    assert {r["id"] for r in blockers["vms"]["records"]} == {v["id"] for v in world["vms"]}
    assert blockers["containers"]["records"] == [{"id": world["container"]["id"], "name": "ct-1"}]
    assert {r["id"] for r in blockers["is_sources"]["records"]} == {s["id"] for s in world["systems"]}


def test_move_transfers_the_group_to_another_device_and_unblocks_deletion(client, db_session):
    world = _world(client)

    r = _post(client, world, _body(world, "move", target_device_id=world["other"]["id"]))

    assert r.status_code == 200, r.text
    assert r.json() == {"action": "move", "vms": 2, "containers": 1, "information_systems": 2}
    db_session.expire_all()
    other_id = world["other"]["id"]
    assert {v.physical_device_id for v in db_session.scalars(select(VirtualMachine))} == {other_id}
    assert db_session.scalars(select(Container)).one().physical_device_id == other_id
    assert {s.owner_id for s in db_session.scalars(select(InformationSystemSource))} == {other_id}
    plan = client.get(f"{API}/devices/{world['host']['id']}/deletion-preview").json()
    assert plan["blockers"] == [] and plan["can_delete"] is True
    assert client.delete(f"{API}/devices/{world['host']['id']}").status_code == 200
    assert client.get(f"{API}/devices/{other_id}/deletion-preview").json()["can_delete"] is False  # теперь блокируют уже здесь


def test_move_part_of_the_group_leaves_the_rest_in_place(client, db_session):
    world = _world(client)

    r = _post(client, world, {"action": "move", "target_device_id": world["other"]["id"], "vm_ids": [world["vms"][0]["id"]]})

    assert r.status_code == 200 and r.json()["vms"] == 1
    db_session.expire_all()
    assert db_session.get(VirtualMachine, world["vms"][0]["id"]).physical_device_id == world["other"]["id"]
    assert db_session.get(VirtualMachine, world["vms"][1]["id"]).physical_device_id == world["host"]["id"]


def test_unbind_keeps_the_records_and_clears_their_link(client, db_session):
    world = _world(client)

    r = _post(client, world, _body(world, "unbind"))

    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(VirtualMachine)) == 2
    assert {v.physical_device_id for v in db_session.scalars(select(VirtualMachine))} == {None}
    assert db_session.scalars(select(Container)).one().physical_device_id is None
    assert db_session.scalar(select(func.count()).select_from(InformationSystem)) == 2  # ИС остались
    assert db_session.scalar(select(func.count()).select_from(InformationSystemSource)) == 0
    assert client.get(f"{API}/devices/{world['host']['id']}/deletion-preview").json()["can_delete"] is True


def _flagged(client, rule: str) -> set[str]:
    """id объектов, у которых проверка данных (из неё считается «Готовность отчёта») нашла проблему по правилу rule."""
    findings = client.get(f"{API}/integrity/consistency", params={"rule": rule, "limit": 1000}).json()["findings"]
    return {f["entity_id"] for f in findings}


def test_unbound_records_show_up_in_data_checks_and_report_readiness(client):
    world = _world(client)
    assert not _flagged(client, "vm_without_host") & {v["id"] for v in world["vms"]}  # пока размещены — замечаний нет
    before = (_sheet(client, 1)["problems"], _sheet(client, 4)["problems"])

    _post(client, world, _body(world, "unbind"))

    assert {v["id"] for v in world["vms"]} <= _flagged(client, "vm_without_host")
    assert world["container"]["id"] in _flagged(client, "container_without_host")
    assert {s["id"] for s in world["systems"]} <= _flagged(client, "is_without_placement")
    # «Готовность отчёта» считается по тем же находкам: число проблем листов 1 и 4 выросло на отвязанные записи.
    assert _sheet(client, 1)["problems"] == before[0] + 2 and _sheet(client, 4)["problems"] == before[1] + 3


def test_moved_records_do_not_become_unbound(client):
    world = _world(client)

    _post(client, world, _body(world, "move", target_device_id=world["other"]["id"]))

    assert not _flagged(client, "vm_without_host") & {v["id"] for v in world["vms"]}
    assert world["container"]["id"] not in _flagged(client, "container_without_host")
    assert not _flagged(client, "is_without_placement") & {s["id"] for s in world["systems"]}


def test_list_of_information_systems_tells_how_many_placements_each_has(client):
    world = _world(client)

    def by_id() -> dict[str, dict]:
        items = client.get(f"{API}/resources/information-systems", params={"limit": 100}).json()["items"]
        return {s["id"]: s for s in items}

    assert by_id()[world["systems"][0]["id"]]["sources_count"] == 1

    _post(client, world, {"action": "unbind", "information_system_ids": [world["systems"][0]["id"]]})

    assert by_id()[world["systems"][0]["id"]]["sources_count"] == 0
    assert by_id()[world["systems"][1]["id"]]["sources_count"] == 1


def test_vm_cannot_be_moved_to_a_device_that_does_not_host_vms(client, db_session):
    world = _world(client)

    r = _post(client, world, {"action": "move", "target_device_id": world["switch"]["id"], "vm_ids": [world["vms"][0]["id"]]})

    assert r.status_code == 422 and "сервер или систему хранения" in r.json()["detail"]
    db_session.expire_all()
    assert db_session.get(VirtualMachine, world["vms"][0]["id"]).physical_device_id == world["host"]["id"]


def test_containers_and_information_systems_can_go_to_any_device(client, db_session):
    world = _world(client)

    r = _post(client, world, {"action": "move", "target_device_id": world["switch"]["id"], "container_ids": [world["container"]["id"]]})

    assert r.status_code == 200
    db_session.expire_all()
    assert db_session.scalars(select(Container)).one().physical_device_id == world["switch"]["id"]


def test_record_not_on_this_device_is_rejected_and_nothing_changes(client, db_session):
    world = _world(client)
    stranger = client.post(f"{API}/resources/vms", json={"name": "vm-x", "physical_device_id": world["other"]["id"]}).json()

    r = _post(client, world, {"action": "unbind", "vm_ids": [world["vms"][0]["id"], stranger["id"]]})

    assert r.status_code == 422
    db_session.expire_all()
    assert db_session.get(VirtualMachine, world["vms"][0]["id"]).physical_device_id == world["host"]["id"]
    assert db_session.get(VirtualMachine, stranger["id"]).physical_device_id == world["other"]["id"]


def test_invalid_requests_are_422(client):
    world = _world(client)
    ok_ids = {"vm_ids": [world["vms"][0]["id"]]}
    assert _post(client, world, {"action": "unbind"}).status_code == 422  # ничего не выбрано
    assert _post(client, world, {"action": "move", **ok_ids}).status_code == 422  # не выбрано, куда
    assert (
        _post(client, world, {"action": "move", "target_device_id": world["host"]["id"], **ok_ids}).status_code == 422
    )  # то же устройство
    assert _post(client, world, {"action": "move", "target_device_id": "no-such", **ok_ids}).status_code == 422
    assert _post(client, world, {"action": "teleport", **ok_ids}).status_code == 422
    assert _post(client, world, {"action": "unbind", "extra": 1, **ok_ids}).status_code == 422  # неизвестные ключи не принимаются
    assert client.post(f"{API}/devices/no-such/dependents", json={"action": "unbind", **ok_ids}).status_code == 404


def test_every_changed_record_is_written_to_the_audit_log(client, db_session):
    world = _world(client)

    _post(client, world, _body(world, "move", target_device_id=world["other"]["id"]))

    details = [e.details for e in db_session.scalars(select(AuditLog).where(AuditLog.action == "UPDATE", AuditLog.details.like("%srv-a%")))]
    assert len(details) == 5 and all("«srv-a» → «srv-b»" in d for d in details)
