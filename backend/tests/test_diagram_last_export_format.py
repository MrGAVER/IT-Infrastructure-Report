"""Код-ревью 2.164.0, п. 1: «последний формат экспорта» запоминает PUT /diagrams/{id}/last-export-format, а не GET .../export.

GET с побочной записью обходил роль viewer (шлюз auth/gate.py считает записью только POST/PUT/PATCH/DELETE) и защиту от CSRF
(SameOriginGuardMiddleware), а в журнал аудита такое изменение не попадало. Узкий PUT проходит оба слоя и пишет аудит.

Запуск: pytest backend/tests/test_diagram_last_export_format.py -v
"""

from __future__ import annotations

import pytest

from app.models import AuditLog, SavedDiagram

from test_resources_access import _enable_auth_with_viewer, _headers

API = "/api/v1/diagrams"


@pytest.fixture()
def diagram(client) -> dict:
    response = client.post(API, json={"name": "Формат экспорта"})
    assert response.status_code == 201, response.text
    return response.json()


def _stored_format(db_session, diagram_id: str):
    db_session.expire_all()
    return db_session.get(SavedDiagram, diagram_id).last_export_format


def _audit_rows(db_session, diagram_id: str) -> list[AuditLog]:
    db_session.expire_all()
    return db_session.query(AuditLog).filter_by(entity_type="diagrams", entity_id=diagram_id).all()


def test_put_remembers_the_format_and_writes_an_audit_entry(client, db_session, diagram):
    before = len(_audit_rows(db_session, diagram["id"]))
    response = client.put(f"{API}/{diagram['id']}/last-export-format", json={"format": "drawio"})
    assert response.status_code == 200
    assert _stored_format(db_session, diagram["id"]) == "drawio"
    entries = _audit_rows(db_session, diagram["id"])
    assert len(entries) == before + 1 and "drawio" in entries[-1].details


def test_the_same_format_again_is_a_no_op_without_new_audit_noise(client, db_session, diagram):
    client.put(f"{API}/{diagram['id']}/last-export-format", json={"format": "svg"})
    entries_after_first = len(_audit_rows(db_session, diagram["id"]))
    assert client.put(f"{API}/{diagram['id']}/last-export-format", json={"format": "svg"}).status_code == 200
    assert len(_audit_rows(db_session, diagram["id"])) == entries_after_first


@pytest.mark.parametrize("body", [{"format": "pdf"}, {"format": ""}, {"format": "x" * 11}, {"format": 5}, {}])
def test_unknown_or_malformed_format_is_422_and_stores_nothing(client, db_session, diagram, body):
    assert client.put(f"{API}/{diagram['id']}/last-export-format", json=body).status_code == 422
    assert _stored_format(db_session, diagram["id"]) is None


def test_unknown_diagram_is_404(client):
    assert client.put(f"{API}/no-such-id/last-export-format", json={"format": "svg"}).status_code == 404


def test_viewer_cannot_change_the_format_by_any_method(client, db_session, diagram):
    admin_token, viewer_token = _enable_auth_with_viewer(client)
    viewer = _headers(viewer_token)

    assert client.put(f"{API}/{diagram['id']}/last-export-format", json={"format": "svg"}, headers=viewer).status_code == 403
    # Именно эта проба из ревью раньше меняла поле от имени viewer: GET с persist_export=true.
    exported = client.get(f"{API}/{diagram['id']}/export", params={"format": "svg", "persist_export": "true"}, headers=viewer)
    assert exported.status_code == 200
    assert _stored_format(db_session, diagram["id"]) is None

    assert client.put(f"{API}/{diagram['id']}/last-export-format", json={"format": "svg"}, headers=_headers(admin_token)).status_code == 200
    assert _stored_format(db_session, diagram["id"]) == "svg"


def test_cross_origin_put_is_blocked_before_the_handler(client, db_session, diagram):
    response = client.put(f"{API}/{diagram['id']}/last-export-format", json={"format": "svg"}, headers={"Origin": "http://evil.example"})
    assert response.status_code == 403
    assert _stored_format(db_session, diagram["id"]) is None
