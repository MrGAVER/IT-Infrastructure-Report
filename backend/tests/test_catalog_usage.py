"""Использование записей справочников: счётчики и список (services/catalog_usage.py, api/catalog_usage.py).

Запуск: pytest backend/tests/test_catalog_usage.py -v
"""

from __future__ import annotations

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.models import (
    Base,
    DeviceCategory,
    DeviceInterface,
    DeviceModel,
    DeviceType,
    DeviceTypeVLAN,
    InterfaceGroup,
    InterfaceGroupOpenPort,
    InterfaceGroupSubinterface,
    InterfaceGroupSubinterfaceOpenPort,
    InterfaceType,
    Manufacturer,
    OpenPort,
    PhysicalDevice,
    ProtocolPortCatalog,
    VLAN,
)
from app.registry import MODEL_MAP
from app.services import sql_batching
from app.services.catalog_usage import CATALOG_REFS, USER_KINDS, usage_counts, usage_records

API = "/api/v1/catalog-usage"


def _add(session, record):
    session.add(record)
    session.flush()
    return record


def _device_type(session) -> DeviceType:
    """Тип устройства для тестовых записей; стартовое наполнение есть не у всех фикстур, поэтому заводим свой."""
    existing = session.scalar(select(DeviceType).where(DeviceType.name == "Тестовый тип"))
    if existing:
        return existing
    category = _add(session, DeviceCategory(name="Тестовая категория"))
    return _add(session, DeviceType(name="Тестовый тип", category_id=category.id))


def _device(session, serial: str, **fields) -> PhysicalDevice:
    return _add(session, PhysicalDevice(serial_number=serial, device_type_id=_device_type(session).id, **fields))


def test_count_and_list_match_for_manufacturer(client, db_session):
    vendor = _add(db_session, Manufacturer(name="Acme"))
    unused = _add(db_session, Manufacturer(name="Acme unused"))
    device_type = _device_type(db_session)
    _add(db_session, DeviceModel(manufacturer_id=vendor.id, device_type_id=device_type.id, model="C3750X"))
    _device(db_session, "SN-10", system_name="sw-10", manufacturer_id=vendor.id)
    _device(db_session, "SN-2", system_name="sw-2", manufacturer_id=vendor.id)
    db_session.commit()

    counts = client.get(f"{API}/manufacturers").json()["counts"]
    items = client.get(f"{API}/manufacturers/{vendor.id}").json()["items"]

    assert counts == {vendor.id: 3}
    assert unused.id not in counts
    assert [(i["kind_label"], i["name"]) for i in items] == [
        ("Модель оборудования", "Acme C3750X"),
        ("Физическое устройство", "sw-2"),
        ("Физическое устройство", "sw-10"),
    ]


def test_one_owner_is_counted_once_and_group_templates_are_included(db_session):
    protocol = _add(db_session, ProtocolPortCatalog(port=64022, protocol_type="TEST"))
    device = _device(db_session, "SN-1", system_name="sw-1")
    port = _add(db_session, DeviceInterface(physical_device_id=device.id, name="Gi0/1"))
    for transport in ("TCP", "UDP"):
        _add(
            db_session,
            OpenPort(owner_type="device_interface", owner_id=port.id, protocol_catalog_id=protocol.id, transport_protocol=transport),
        )
    group = _add(db_session, InterfaceGroup(physical_device_id=device.id, name="Uplinks"))
    vlan = _add(db_session, VLAN(vlan_id=10, name="users"))
    template = _add(db_session, InterfaceGroupSubinterface(group_id=group.id, vlan_id=vlan.id))
    _add(db_session, InterfaceGroupOpenPort(group_id=group.id, protocol_catalog_id=protocol.id))
    _add(db_session, InterfaceGroupSubinterfaceOpenPort(subinterface_id=template.id, protocol_catalog_id=protocol.id))

    assert usage_counts(db_session, "protocol-port-catalog")[protocol.id] == 2
    assert [(r.kind, r.name) for r in usage_records(db_session, "protocol-port-catalog", protocol.id)] == [
        ("interface_group", "sw-1 / Uplinks"),
        ("device_interface", "sw-1 / Gi0/1"),
    ]


def test_record_leads_to_the_object_that_can_be_opened(db_session):
    """Порт и группа открываются через своё устройство; висячий владелец — без ссылки."""
    protocol = _add(db_session, ProtocolPortCatalog(port=64024, protocol_type="TEST"))
    device = _device(db_session, "SN-1", system_name="sw-1")
    port = _add(db_session, DeviceInterface(physical_device_id=device.id, name="Gi0/1"))
    group = _add(db_session, InterfaceGroup(physical_device_id=device.id, name="Uplinks"))
    for owner_type, owner_id in (("device_interface", port.id), ("virtual_machine", "00000000-dead")):
        _add(db_session, OpenPort(owner_type=owner_type, owner_id=owner_id, protocol_catalog_id=protocol.id, transport_protocol="TCP"))
    _add(db_session, InterfaceGroupOpenPort(group_id=group.id, protocol_catalog_id=protocol.id))

    records = usage_records(db_session, "protocol-port-catalog", protocol.id)

    assert {r.kind: (r.target_type, r.target_id, r.target_port_id) for r in records} == {
        "device_interface": ("physical_device", device.id, port.id),
        "interface_group": ("physical_device", device.id, None),
        "virtual_machine": (None, None, None),
    }


@pytest.mark.parametrize("through_subinterface", [False, True])
def test_protocol_used_only_by_port_group_cannot_be_deleted(client, db_session, through_subinterface):
    protocol = _add(db_session, ProtocolPortCatalog(port=64025, protocol_type="TEST"))
    device = _device(db_session, "SN-1", system_name="sw-1")
    group = _add(db_session, InterfaceGroup(physical_device_id=device.id, name="Uplinks"))
    if through_subinterface:
        vlan = _add(db_session, VLAN(vlan_id=11, name="users"))
        template = _add(db_session, InterfaceGroupSubinterface(group_id=group.id, vlan_id=vlan.id))
        model, owner = InterfaceGroupSubinterfaceOpenPort, {"subinterface_id": template.id}
    else:
        model, owner = InterfaceGroupOpenPort, {"group_id": group.id}
    _add(db_session, model(protocol_catalog_id=protocol.id, **owner))
    db_session.commit()

    response = client.delete(f"/api/v1/resources/protocol-port-catalog/{protocol.id}")

    assert response.status_code == 409
    assert "групп портов: 1" in response.text
    db_session.expire_all()
    assert db_session.scalar(select(func.count()).select_from(model)) == 1
    assert db_session.get(ProtocolPortCatalog, protocol.id) is not None


def test_no_foreign_key_to_a_catalog_cascades():
    """Страж: ON DELETE CASCADE на справочник молча удаляет чужие данные вместе с его записью."""
    catalogs = {MODEL_MAP[resource].__tablename__ for resource in CATALOG_REFS}
    cascading = {
        (table.name, column.name)
        for table in Base.metadata.sorted_tables
        for column in table.columns
        for fk in column.foreign_keys
        if fk.column.table.name in catalogs and fk.ondelete == "CASCADE"
    }
    assert cascading == set()


def test_database_itself_refuses_to_delete_a_protocol_used_by_a_port_group(db_session):
    """Второй рубеж после прикладной проверки: прямой DELETE в обход неё тоже отклоняется."""
    protocol = _add(db_session, ProtocolPortCatalog(port=64026, protocol_type="TEST"))
    device = _device(db_session, "SN-1", system_name="sw-1")
    group = _add(db_session, InterfaceGroup(physical_device_id=device.id, name="Uplinks"))
    _add(db_session, InterfaceGroupOpenPort(group_id=group.id, protocol_catalog_id=protocol.id))

    with pytest.raises(IntegrityError):
        db_session.execute(delete(ProtocolPortCatalog).where(ProtocolPortCatalog.id == protocol.id))


def test_group_record_lists_template_subinterfaces_using_the_protocol(db_session):
    """В окне группы раскрываются только подинтерфейсы с этим протоколом — по номерам VLAN и без повторов."""
    protocol = _add(db_session, ProtocolPortCatalog(port=64027, protocol_type="TEST"))
    other = _add(db_session, ProtocolPortCatalog(port=64028, protocol_type="TEST"))
    device = _device(db_session, "SN-1", system_name="sw-1")
    group = _add(db_session, InterfaceGroup(physical_device_id=device.id, name="Uplinks"))
    templates = {}
    for number, catalog_id in ((30, protocol.id), (20, other.id), (10, protocol.id)):
        vlan = _add(db_session, VLAN(vlan_id=number, name=f"v{number}"))
        templates[number] = _add(db_session, InterfaceGroupSubinterface(group_id=group.id, vlan_id=vlan.id)).id
        for transport in ("TCP", "UDP"):
            _add(
                db_session,
                InterfaceGroupSubinterfaceOpenPort(
                    subinterface_id=templates[number], protocol_catalog_id=catalog_id, transport_protocol=transport
                ),
            )

    (record,) = usage_records(db_session, "protocol-port-catalog", protocol.id)

    assert record.kind == "interface_group"
    assert record.target_subinterface_ids == (templates[10], templates[30])


def test_names_are_loaded_in_batches(db_session, monkeypatch):
    monkeypatch.setattr(sql_batching, "IN_CHUNK_SIZE", 2)
    interface_type = _add(db_session, InterfaceType(name="Test-type"))
    device = _device(db_session, "SN-1", system_name="sw-1")
    for number in range(5):
        _add(db_session, DeviceInterface(physical_device_id=device.id, name=f"Gi0/{number}", interface_type_id=interface_type.id))

    records = usage_records(db_session, "interface-types", interface_type.id)

    assert [r.name for r in records] == [f"sw-1 / Gi0/{n}" for n in range(5)]


@pytest.mark.parametrize("resource", sorted(CATALOG_REFS))
def test_empty_catalog_query_runs_for_every_resource(client, resource):
    assert client.get(f"{API}/{resource}").status_code == 200


@pytest.mark.parametrize("path", ["/devices", "/unknown", "/manufacturers/00000000-0000-0000-0000-000000000000"])
def test_unknown_catalog_or_record_is_404(client, path):
    assert client.get(f"{API}{path}").status_code == 404


def test_every_foreign_key_to_a_catalog_is_counted():
    """Страж: новая связь со справочником должна попасть в CATALOG_REFS, иначе счётчик молча занизит использование."""
    ignored = {(DeviceTypeVLAN.__tablename__, "device_type_id")}  # настройка самого типа, удаляется вместе с ним
    for resource, refs in CATALOG_REFS.items():
        catalog_table = MODEL_MAP[resource].__tablename__
        in_schema = {
            (table.name, column.name)
            for table in Base.metadata.sorted_tables
            for column in table.columns
            for fk in column.foreign_keys
            if fk.column.table.name == catalog_table
        }
        counted = {(ref.column.class_.__tablename__, ref.column.key) for ref in refs}
        assert counted == in_schema - ignored, resource


def test_every_user_kind_has_a_label_and_name_loader():
    fixed = {ref.kind for refs in CATALOG_REFS.values() for ref in refs if isinstance(ref.kind, str)}
    assert fixed <= set(USER_KINDS)
