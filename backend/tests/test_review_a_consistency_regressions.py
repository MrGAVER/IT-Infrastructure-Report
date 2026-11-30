"""Регрессионные тесты замечаний кода-ревью ветки integration/single-instance-lock-and-ui-fixes-2026-11-28 к проверке данных (A-*).

Исходно воспроизводящие (красные на коде ветки); после исправлений — постоянные тесты.
"""

from __future__ import annotations

from datetime import datetime

from test_consistency_approvals import APPROVALS, _duplicate_finding, _duplicate_ip


def test_a5_approval_time_carries_the_utc_offset(client, db_session):
    """Время одобрения — ISO 8601 со смещением, как во всех остальных ответах API: скрипт не должен прочитать его как местное время."""
    _duplicate_ip(db_session)
    fingerprint = _duplicate_finding(client)["fingerprint"]
    created = client.post(APPROVALS, json={"fingerprint": fingerprint}).json()

    for approved_at in (created["approval"]["approved_at"], _duplicate_finding(client)["approval"]["approved_at"]):
        assert approved_at.endswith("+00:00"), f"время одобрения без смещения часового пояса: {approved_at}"
        assert datetime.fromisoformat(approved_at).utcoffset().total_seconds() == 0


# --- A-2: отпечаток не зависит от отображаемого текста ---------------------------------------------------------------------------------

import dataclasses  # noqa: E402

import pytest  # noqa: E402

from app.constants import OwnerType  # noqa: E402
from app.models import (  # noqa: E402
    Building,
    Container,
    CryptoProtectionMeans,
    InformationSystem,
    InformationSystemSource,
    Rack,
    Room,
    VirtualMachine,
)
from app.services.consistency import RULES, run_checks  # noqa: E402
from app.services.consistency.model import Category, Finding, Severity, ref  # noqa: E402
from test_consistency_checks import _device, _ip, _of_rule, _port, _save  # noqa: E402


def _location_mismatch(session):
    """Устройство, у которого здание, помещение и стойка не согласуются (обе проблемы правила сразу).

    Устройство: здание «Корпус А», помещение «Серверная» (оно в «Корпусе Б»), стойка «Стойка 1» (она в помещении «Архив»,
    а не в «Серверной»)."""
    stated = _save(session, Building(name="Корпус А"))
    actual = _save(session, Building(name="Корпус Б"))
    room = _save(session, Room(building_id=actual.id, name="Серверная"))
    other_room = _save(session, Room(building_id=actual.id, name="Архив"))
    rack = _save(session, Rack(room_id=other_room.id, name="Стойка 1"))
    device = _device(session, system_name="srv-loc", building_id=stated.id, room_id=room.id, rack_id=rack.id)
    return {"stated": stated, "actual": actual, "room": room, "other_room": other_room, "rack": rack, "device": device}


def _fingerprint_of(client, rule_code: str) -> str:
    (found,) = _of_rule(client, rule_code)
    return found["fingerprint"]


def test_a2_fingerprint_survives_renaming_a_building(client, db_session):
    objects = _location_mismatch(db_session)
    before = _fingerprint_of(client, "device_location_mismatch")

    objects["stated"].name = "Главный корпус"
    objects["actual"].name = "Корпус Б (бывший склад)"
    db_session.commit()

    assert _fingerprint_of(client, "device_location_mismatch") == before


@pytest.mark.parametrize("renamed", ["stated", "actual", "room", "other_room", "rack", "device"])
def test_a2_renaming_any_object_named_in_the_message_does_not_change_the_fingerprint(client, db_session, renamed):
    """Здание, помещение, стойка и устройство, названные в тексте сообщения, — подписи: их переименование проблему не меняет."""
    objects = _location_mismatch(db_session)
    before = _of_rule(client, "device_location_mismatch")[0]

    target = objects[renamed]
    if renamed == "device":
        target.system_name = "srv-renamed"
    else:
        target.name = f"{target.name} (переименовано)"
    db_session.commit()
    after = _of_rule(client, "device_location_mismatch")[0]

    assert after["message"] != before["message"], "переименование видно в тексте сообщения"
    assert after["fingerprint"] == before["fingerprint"]


def test_a2_a_change_of_substance_changes_the_fingerprint(client, db_session):
    objects = _location_mismatch(db_session)
    before = _fingerprint_of(client, "device_location_mismatch")

    third = _save(db_session, Building(name="Корпус В"))
    objects["room"].building_id = third.id  # у помещения другое здание
    db_session.commit()
    after_room_moved = _fingerprint_of(client, "device_location_mismatch")
    assert after_room_moved != before

    other_room = _save(db_session, Room(building_id=third.id, name="Склад"))
    objects["rack"].room_id = other_room.id  # стойка в другом помещении
    db_session.commit()
    assert _fingerprint_of(client, "device_location_mismatch") not in {before, after_room_moved}


def test_a2_the_text_of_a_missing_field_label_is_not_part_of_the_fingerprint():
    """Правка русской подписи («здание» → «корпус») не должна тихо обнулять одобрения: суть — код поля."""
    kwargs = dict(
        rule="device_location_incomplete",
        severity=Severity.WARNING,
        category=Category.COMPLETENESS,
        entity_type="physical_device",
        entity_id="d-1",
        entity_name="srv",
        message="m",
    )
    old_wording = Finding(**kwargs, details={"missing": ["здание", "помещение"]}, identity={"missing": ["building", "room"]})
    new_wording = Finding(**kwargs, details={"missing": ["корпус", "комната"]}, identity={"missing": ["building", "room"]})
    other_field = Finding(**kwargs, details={"missing": ["здание"]}, identity={"missing": ["building"]})

    assert old_wording.fingerprint == new_wording.fingerprint
    assert old_wording.fingerprint != other_field.fingerprint
    assert old_wording.legacy_fingerprint != new_wording.legacy_fingerprint, "по прежней формуле подпись входила в отпечаток"


def test_a2_without_identity_the_fingerprint_is_computed_from_details_as_before():
    finding = Finding(
        rule="r",
        severity=Severity.INFO,
        category=Category.CONSISTENCY,
        entity_type="t",
        entity_id="1",
        entity_name="n",
        message="m",
        details={"x": 1},
    )
    assert finding.fingerprint == finding.legacy_fingerprint
    assert finding.fingerprint != dataclasses.replace(finding, details={"x": 2}).fingerprint


def test_a2_identity_references_are_reduced_to_type_and_id():
    base = dict(
        rule="r", severity=Severity.INFO, category=Category.CONSISTENCY, entity_type="t", entity_id="1", entity_name="n", message="m"
    )
    one = Finding(**base, identity={"building": ref("building", "b-1")})
    renamed = Finding(**base, identity={"building": {**ref("building", "b-1"), "name": "другое имя"}})
    other = Finding(**base, identity={"building": ref("building", "b-2")})
    assert one.fingerprint == renamed.fingerprint != other.fingerprint


def test_a2_the_details_and_json_of_the_report_do_not_change(client, db_session):
    """`identity` — внутреннее поле: ответ API (details, message) прежний, текст для показа остаётся в details."""
    _location_mismatch(db_session)
    (found,) = _of_rule(client, "device_location_mismatch")

    assert "identity" not in found
    assert set(found["details"]) == {"problems"}
    assert any("находится в здании" in problem for problem in found["details"]["problems"])


@pytest.mark.parametrize(
    ("rule_code", "make", "change"),
    [
        (
            "device_location_incomplete",
            lambda s: _device(s, system_name="srv-no-room", building_id=_save(s, Building(name="Корпус")).id),
            lambda s, obj: setattr(obj, "building_id", None) or None,
        ),
        (
            "device_identity_incomplete",
            lambda s: _device(s, system_name="srv-no-os"),
            lambda s, obj: setattr(obj, "model_id", None) or None,
        ),
    ],
    ids=["location_incomplete", "identity_incomplete"],
)
def test_a2_a_different_missing_field_is_a_different_problem(client, db_session, rule_code, make, change):
    obj = make(db_session)
    before = _fingerprint_of(client, rule_code)

    change(db_session, obj)
    db_session.commit()

    assert _fingerprint_of(client, rule_code) != before


def test_a2_one_more_external_source_does_not_change_the_fingerprint(client, db_session):
    system = _save(db_session, InformationSystem(name="Открытая ИС"))
    _save(db_session, InformationSystemSource(information_system_id=system.id, source_type="manual", external_interaction=True))
    before = _fingerprint_of(client, "is_external_without_crypto")

    _save(db_session, InformationSystemSource(information_system_id=system.id, source_type="manual", external_interaction=True))
    after = _of_rule(client, "is_external_without_crypto")[0]

    assert after["details"]["external_sources"] == 2, "число по-прежнему показывается"
    assert after["fingerprint"] == before


# --- A-3: коллизия отпечатков двух разных дефектов -------------------------------------------------------------------------------------


def test_a3_two_different_crypto_defects_have_different_fingerprints(client, db_session):
    means = _save(db_session, CryptoProtectionMeans(name="СКЗИ-1"))
    flag_only = _save(db_session, InformationSystem(name="Флаг без средства", crypto_protection_enabled=True))
    means_only = _save(db_session, InformationSystem(name="Средство без флага", crypto_protection_description_id=means.id))

    findings = {item["entity_id"]: item["fingerprint"] for item in _of_rule(client, "is_crypto_mismatch")}

    assert findings[flag_only.id] != findings[means_only.id]
    # и для ОДНОГО объекта: перевод из состояния 1 в состояние 2 — другой отпечаток
    flag_only.crypto_protection_enabled = False
    flag_only.crypto_protection_description_id = means.id
    db_session.commit()
    after = {item["entity_id"]: item["fingerprint"] for item in _of_rule(client, "is_crypto_mismatch")}
    assert after[flag_only.id] != findings[flag_only.id]


def test_a3_an_approval_of_one_crypto_state_does_not_cover_the_other(client, db_session):
    from app.services.consistency.approvals import approve_finding

    means = _save(db_session, CryptoProtectionMeans(name="СКЗИ-2"))
    system = _save(db_session, InformationSystem(name="Переключаемая ИС", crypto_protection_enabled=True))
    (state_one,) = run_checks(db_session, rules=["is_crypto_mismatch"])
    approve_finding(db_session, state_one.fingerprint, "так задумано")

    system.crypto_protection_enabled = False  # теперь средство выбрано, а признак снят — другой дефект
    system.crypto_protection_description_id = means.id
    db_session.commit()
    (found,) = _of_rule(client, "is_crypto_mismatch")

    assert found["severity"] == "warning"
    assert found["approved"] is False, "одобрение состояния 1 молча действует на состояние 2"


def _populate_every_rule(session) -> None:
    """База с находками каждого правила (для свойства «отпечатки в отчёте уникальны»)."""
    from app.models import Connection, ConnectionType, InterfaceVLAN, VLAN

    # адресация и имена
    a, b = _device(session, system_name="dup-a"), _device(session, system_name="dup-b")
    for device in (a, b):
        _ip(session, OwnerType.DEVICE_INTERFACE, _port(session, device).id, "10.9.9.9")
    _device(session, system_name="same-name")
    _device(session, system_name="same-name")
    _ip(session, OwnerType.DEVICE_INTERFACE, _port(session, _device(session, system_name="bad-ip")).id, "300.1.1.1")

    # подключения
    kind = _save(session, ConnectionType(name="витая пара"))

    def link(source, destination):
        return _save(
            session,
            Connection(source_interface_id=source.id, destination_interface_id=destination.id, connection_type_id=kind.id, is_active=True),
        )

    p1, p2 = (_port(session, _device(session, system_name=f"c-{n}"), "Gi0/1", is_data_transfer=False) for n in (1, 2))
    link(p1, p2)  # без назначения
    p3 = _port(session, _device(session, system_name="c-3"), "Gi0/1", is_data_transfer=True)
    link(p2, p3)  # порт p2 — назначение первого подключения и источник второго
    same = _device(session, system_name="c-loop")
    link(_port(session, same, "Gi0/1", is_data_transfer=True), _port(session, same, "Gi0/2", is_data_transfer=True))  # петля
    n1, n2 = (_port(session, _device(session, system_name=f"n-{n}"), "Gi0/1", is_data_transfer=True) for n in (1, 2))
    _ip(session, OwnerType.DEVICE_INTERFACE, n1.id, "10.0.0.1", prefix_length=24)
    _ip(session, OwnerType.DEVICE_INTERFACE, n2.id, "10.0.1.1", prefix_length=24)
    link(n1, n2)  # разные подсети
    acc_a = _port(session, _device(session, system_name="acc-a"), "Gi0/1", is_data_transfer=True, vlan_mode="access")
    acc_b = _port(session, _device(session, system_name="acc-b"), "Gi0/1", is_data_transfer=True, vlan_mode="access")
    link(acc_a, acc_b)  # access без VLAN
    many = _port(session, _device(session, system_name="acc-c"), "Gi0/1", is_data_transfer=True, vlan_mode="access")
    for number in (101, 102):
        vlan = _save(session, VLAN(vlan_id=number, name=f"v{number}"))
        _save(session, InterfaceVLAN(interface_id=many.id, vlan_id=vlan.id, mode="access"))
    link(
        many, _port(session, _device(session, system_name="acc-d"), "Gi0/1", is_data_transfer=True, vlan_mode="access")
    )  # access с несколькими VLAN

    # информационные системы (обе криптоошибки, внешнее взаимодействие)
    means = _save(session, CryptoProtectionMeans(name="СКЗИ-всё"))
    _save(session, InformationSystem(name="ИС-1", crypto_protection_enabled=True))
    _save(session, InformationSystem(name="ИС-2", crypto_protection_description_id=means.id))
    external = _save(session, InformationSystem(name="ИС-3"))
    _save(session, InformationSystemSource(information_system_id=external.id, source_type="manual", external_interaction=True))

    # инвентарь и виртуализация
    _location_mismatch(session)
    _device(session, system_name="no-place")  # здание/помещение не указаны
    _save(session, VirtualMachine(name="vm-1"))
    _save(session, Container(name="ct-1"))
    _device(session, system_name=None, manufacturer_id=None, model_id=None)  # паспорт неполон


def test_a3_fingerprints_in_the_report_are_unique_for_findings_of_every_rule(db_session):
    """Страж против новых правил с пустым `details`: у двух разных находок не должно быть одного отпечатка."""
    _populate_every_rule(db_session)

    findings = run_checks(db_session)

    assert {item.rule for item in findings} == set(RULES), f"в базе нет находок правил: {sorted(set(RULES) - {i.rule for i in findings})}"
    assert len({item.fingerprint for item in findings}) == len(findings)


# --- перенос одобрений, выданных до введения identity (версия с отпечатками уже использовалась) ---------------------------------------


def _legacy_approval(session, finding: Finding, *, fingerprint: str | None = None):
    """Одобрение «из прошлой версии»: отпечаток посчитан по прежней формуле."""
    from app.models import ConsistencyApproval

    return _save(
        session,
        ConsistencyApproval(
            fingerprint=fingerprint or finding.legacy_fingerprint,
            rule=finding.rule,
            entity_type=finding.entity_type,
            entity_id=finding.entity_id,
            entity_name=finding.entity_name,
            message=finding.message,
            comment="старое одобрение",
            approved_by="anna",
        ),
    )


def test_rekey_moves_an_approval_made_under_the_old_formula_to_the_new_fingerprint(client, db_session):
    from app.services.consistency.approvals import rekey_legacy_approvals

    _location_mismatch(db_session)
    (finding,) = run_checks(db_session, rules=["device_location_mismatch"])
    assert finding.fingerprint != finding.legacy_fingerprint, "у правила формула изменилась"
    row = _legacy_approval(db_session, finding)

    assert rekey_legacy_approvals(db_session) == 1

    db_session.refresh(row)
    assert row.fingerprint == finding.fingerprint and row.comment == "старое одобрение" and row.approved_by == "anna"
    assert _of_rule(client, "device_location_mismatch")[0]["approved"] is True, "одобрение действует и после переноса"
    assert rekey_legacy_approvals(db_session) == 0, "повторный вызов ничего не меняет"


def test_rekeyed_approval_survives_a_building_rename_which_the_old_formula_did_not(client, db_session):
    from app.services.consistency.approvals import rekey_legacy_approvals

    objects = _location_mismatch(db_session)
    (finding,) = run_checks(db_session, rules=["device_location_mismatch"])
    _legacy_approval(db_session, finding)
    rekey_legacy_approvals(db_session)

    objects["stated"].name = "Главный корпус"
    db_session.commit()

    assert _of_rule(client, "device_location_mismatch")[0]["approved"] is True


def test_rekey_does_not_revive_an_approval_that_had_already_lost_force(client, db_session):
    """Здание переименовали ДО обновления: по прежней формуле одобрение уже не действовало — перенос его не оживляет."""
    from app.models import ConsistencyApproval
    from app.services.consistency.approvals import rekey_legacy_approvals

    objects = _location_mismatch(db_session)
    (finding,) = run_checks(db_session, rules=["device_location_mismatch"])
    stale = _legacy_approval(db_session, finding)
    objects["stated"].name = "Переименовано до обновления"  # прежний отпечаток теперь не совпадает с текущей находкой
    db_session.commit()

    assert rekey_legacy_approvals(db_session) == 0
    assert db_session.get(ConsistencyApproval, stale.id).fingerprint == finding.legacy_fingerprint
    assert _of_rule(client, "device_location_mismatch")[0]["approved"] is False


def test_rekey_leaves_approvals_of_rules_whose_formula_did_not_change(db_session):
    from app.services.consistency.approvals import rekey_legacy_approvals

    _populate_every_rule(db_session)
    finding = run_checks(db_session, rules=["connection_without_purpose"])[0]
    assert finding.fingerprint == finding.legacy_fingerprint
    _legacy_approval(db_session, finding)

    assert rekey_legacy_approvals(db_session) == 0


def test_rekey_skips_it_when_the_new_fingerprint_is_already_approved(db_session):
    from app.models import ConsistencyApproval
    from app.services.consistency.approvals import approve_finding, rekey_legacy_approvals

    _location_mismatch(db_session)
    (finding,) = run_checks(db_session, rules=["device_location_mismatch"])
    approve_finding(db_session, finding.fingerprint, "новое одобрение")
    old = _legacy_approval(db_session, finding)

    assert rekey_legacy_approvals(db_session) == 0
    assert db_session.get(ConsistencyApproval, old.id).fingerprint == finding.legacy_fingerprint


def test_rekey_does_nothing_without_approvals(db_session, sql_log):
    from app.services.consistency.approvals import rekey_legacy_approvals

    _populate_every_rule(db_session)
    sql_log.clear()

    assert rekey_legacy_approvals(db_session) == 0
    assert not [q for q in sql_log if "FROM physical_devices" in q], "при пустой таблице одобрений проверки не запускаются"


def test_a_legacy_crypto_approval_moves_to_the_current_state_and_does_not_cover_the_other(client, db_session):
    """Старая коллизия: одобрение имело один отпечаток на оба состояния. После переноса оно принадлежит текущему состоянию, а не обоим."""
    from app.services.consistency.approvals import rekey_legacy_approvals

    means = _save(db_session, CryptoProtectionMeans(name="СКЗИ-3"))
    system = _save(db_session, InformationSystem(name="ИС с флагом", crypto_protection_enabled=True))
    (state_one,) = run_checks(db_session, rules=["is_crypto_mismatch"])
    _legacy_approval(db_session, state_one)

    assert rekey_legacy_approvals(db_session) == 1
    assert _of_rule(client, "is_crypto_mismatch")[0]["approved"] is True

    system.crypto_protection_enabled = False
    system.crypto_protection_description_id = means.id
    db_session.commit()
    assert _of_rule(client, "is_crypto_mismatch")[0]["approved"] is False


def test_startup_hook_rekeys_approvals_and_survives_a_failure(client, db_session, monkeypatch, caplog):
    import app.main as app_main
    from app.models import ConsistencyApproval

    _location_mismatch(db_session)
    (finding,) = run_checks(db_session, rules=["device_location_mismatch"])
    row = _legacy_approval(db_session, finding)

    app_main.rekey_approvals_on_startup()
    db_session.refresh(row)
    assert row.fingerprint == finding.fingerprint

    def broken(session):
        raise RuntimeError("сбой проверки")

    monkeypatch.setattr(app_main, "rekey_legacy_approvals", broken)
    with caplog.at_level("ERROR"):
        app_main.rekey_approvals_on_startup()  # не бросает: запуск сервера из-за переноса падать не должен
    assert "Не удалось перенести одобрения" in caplog.text
    assert db_session.get(ConsistencyApproval, row.id) is not None


# --- A-8 ----------------------------------------------------------------------------------------------------------------------------------


def test_a8_a_subinterface_whose_parent_port_is_missing_does_not_get_the_subinterface_id_as_a_device(db_session, monkeypatch):
    """В согласованной БД недостижимо (каскад), но запасная ветка не должна выдавать id подинтерфейса за id устройства."""
    from app.services.consistency import _owners

    monkeypatch.setattr(_owners, "_subinterfaces", lambda session, ids: {"sub-1": ("Gi0/1.10", "ghost-port")})

    holder = _owners.resolve_ip_owners(db_session, [(OwnerType.DEVICE_SUBINTERFACE, "sub-1")])[(OwnerType.DEVICE_SUBINTERFACE, "sub-1")]

    assert holder.entity_type != "physical_device", "ссылка не должна вести на несуществующее устройство"
    assert holder.entity_id == "sub-1" and holder.name == "sub-1", (
        "владелец остаётся как есть — с id, который ловит диагностика висячих ссылок"
    )


def test_a8_a_subinterface_with_a_parent_port_still_resolves_to_its_device(client, db_session):
    device = _device(db_session, system_name="srv-sub")
    port = _port(db_session, device)
    from app.models import VLAN, DeviceSubinterface
    from app.services.consistency import _owners

    vlan = _save(db_session, VLAN(vlan_id=10, name="v10"))
    sub = _save(db_session, DeviceSubinterface(parent_interface_id=port.id, name="Gi0/1.10", vlan_id=vlan.id))

    holder = _owners.resolve_ip_owners(db_session, [(OwnerType.DEVICE_SUBINTERFACE, sub.id)])[(OwnerType.DEVICE_SUBINTERFACE, sub.id)]

    assert holder.entity_type == "physical_device" and holder.entity_id == device.id and holder.place == "Gi0/1.10"


def test_a8_ok_is_always_true_for_the_approved_selection(client, db_session):
    """Документированная особенность: `ok` при approval=approved всегда true — это не «проблем нет вообще»."""
    _duplicate_ip(db_session)
    fingerprint = _duplicate_finding(client)["fingerprint"]
    client.post(APPROVALS, json={"fingerprint": fingerprint})
    _device(db_session, system_name="twin")
    _device(db_session, system_name="twin")  # вторая, неодобренная проблема
    base = "/api/v1/integrity/consistency"

    assert client.get(base, params={"approval": "approved"}).json()["ok"] is True
    assert client.get(base, params={"approval": "active"}).json()["ok"] is False
    assert client.get(base, params={"approval": "all"}).json()["ok"] is False
