"""Управляющие символы (недопустимые в XML): чистка на входе, при восстановлении, миграцией и при формировании файлов.

Запуск: pytest backend/tests/test_control_characters.py -v
"""

from __future__ import annotations

import dataclasses
import io
import json
import xml.etree.ElementTree as ET
import zipfile

import pytest
import sqlalchemy as sa
from deletion_world import API, RES, first_id, rich_device, rich_system, rich_vm
from docx import Document
from fastapi.testclient import TestClient
from migration_support import insert_row, migrate
from openpyxl import load_workbook

from app import config
from app.main import create_app
from app.models import Base
from app.services.report_seed_templates import default_registry_template_config
from app.services.request_text import clean_json_body

DIRTY = "\x01\x0b"  # недопустимый в XML символ и «мягкий перенос» из Word (Shift+Enter)
DEVICES = f"{RES}/devices"


def _device_body(client, **extra) -> dict:
    return {"device_type_id": first_id(client, "device-types"), "serial_number": "S-1", **extra}


class TestRequestBodies:
    def test_soft_line_break_becomes_space_and_control_chars_vanish(self, client):
        response = client.post(DEVICES, json=_device_body(client, system_name="core\x0bsw\x01"))

        assert response.status_code == 201, response.text
        assert response.json()["system_name"] == "core sw"

    def test_duplicate_name_is_detected_after_cleaning(self, client):
        assert client.post(DEVICES, json=_device_body(client, system_name="core sw")).status_code == 201

        response = client.post(DEVICES, json={**_device_body(client, system_name="core\x0bsw"), "serial_number": "S-2"})

        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "DUPLICATE_SYSTEM_NAME"

    def test_required_field_of_control_chars_only_is_rejected(self, client):
        response = client.post(DEVICES, json={**_device_body(client), "serial_number": "\x01\x02"})

        assert response.status_code == 422, response.text

    def test_lone_surrogate_does_not_crash_and_normal_text_survives(self, client):
        body = _device_body(client, system_name="ok\ud800", description="😀 строка 1\n\tстрока 2")

        response = client.post(DEVICES, content=json.dumps(body), headers={"Content-Type": "application/json"})

        assert response.status_code == 201, response.text
        assert response.json()["system_name"] == "ok"
        assert response.json()["description"] == "😀 строка 1\n\tстрока 2"

    def test_password_is_not_rewritten(self, client):
        password = "Pa\x0bss1234"
        created = client.post("/api/v1/auth/users", json={"username": "admin", "password": password, "role": "admin"})
        assert created.status_code == 201, created.text

        assert client.post("/api/v1/auth/login", json={"username": "admin", "password": password}).status_code == 200
        assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "Pa ss1234"}).status_code == 401

    def test_surrogate_inside_password_does_not_break_the_cleaning_layer(self):
        body = b'{"password": "p\\ud800", "name": "a\\u0001"}'

        cleaned = clean_json_body(body)

        assert json.loads(cleaned) == {"password": "p\ud800", "name": "a"}

    def test_streamed_body_over_the_limit_is_still_413(self, client):
        app = create_app(dataclasses.replace(config.settings, max_request_body_bytes=100))
        limited = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000), raise_server_exceptions=False)

        response = limited.post(f"{RES}/buildings", content=iter([b'{"name": "', b"x" * 500, b'"}']))

        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "REQUEST_BODY_TOO_LARGE"

    def test_broken_json_is_still_rejected_as_before(self, client):
        response = client.post(DEVICES, content=b'{"serial_number": "\\u0001', headers={"Content-Type": "application/json"})

        assert response.status_code == 422


def _spoil(db_session) -> None:
    """Дописывает запрещённые символы в текстовые поля прямо в БД — как у записей, сохранённых до исправления."""
    columns = {"name", "system_name", "serial_number", "description", "details", "purpose", "localization"}
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if column.name in columns and isinstance(column.type, sa.String):
                db_session.execute(table.update().where(column.isnot(None)).values({column.name: column + DIRTY}))
    db_session.commit()
    db_session.expire_all()


def _assert_xml_parts_are_valid(payload: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(payload)) as package:
        for name in package.namelist():
            if name.endswith((".xml", ".rels")):
                ET.fromstring(package.read(name))


def _download(client, response) -> bytes:
    assert response.status_code == 200, response.text
    url = response.json()["download_url"]
    return client.get(url).content


@pytest.fixture()
def spoiled(client, db_session):
    rich_device(client)
    rich_system(client)
    rich_vm(client)
    _spoil(db_session)
    return client


class TestExportsSurviveDirtyRows:
    def test_inventory_report(self, spoiled):
        load_workbook(io.BytesIO(_download(spoiled, spoiled.post(f"{API}/reports/inventory"))))

    def test_audit_log_report(self, spoiled):
        load_workbook(io.BytesIO(_download(spoiled, spoiled.post(f"{API}/reports/audit-log"))))

    def test_structural_appendix(self, spoiled):
        payload = _download(spoiled, spoiled.post(f"{API}/reports/structural-appendix", json={"is_name": f"ИС{DIRTY}"}))

        Document(io.BytesIO(payload))
        _assert_xml_parts_are_valid(payload)

    @pytest.mark.parametrize("fmt", ["xlsx", "docx"])
    def test_report_builder(self, spoiled, db_session, fmt):
        columns = [{"header": "Имя", "source": "field", "path": "system_name"}]
        if fmt == "xlsx":
            config = default_registry_template_config()
            created = spoiled.post(f"{API}/report-templates", json={"name": "t", "format": fmt, "config": config})
            assert created.status_code == 201, created.text
            template_id = created.json()["id"]
            config["sheets"][0]["title"] = "Лист" + DIRTY
        else:
            blocks = [
                {"type": "heading", "text": "Заголовок"},
                {"type": "paragraph", "text": "Абзац"},
                {"type": "table", "root_entity": "devices", "columns": columns},
            ]
            created = spoiled.post(f"{API}/report-templates", json={"name": "t", "format": fmt, "config": {"blocks": blocks}})
            assert created.status_code == 201, created.text
            template_id = created.json()["id"]
            for block in blocks[:2]:
                block["text"] += DIRTY
            columns[0]["header"] += DIRTY
            config = {"blocks": blocks}
        table = Base.metadata.tables["report_templates"]  # как у шаблона, сохранённого до чистки входных данных
        db_session.execute(table.update().where(table.c.id == template_id).values(config=json.dumps(config)))
        db_session.commit()
        db_session.expire_all()

        payload = _download(spoiled, spoiled.post(f"{API}/report-templates/{template_id}/generate"))

        _assert_xml_parts_are_valid(payload)

    @pytest.mark.parametrize("fmt", ["svg", "drawio", "vsdx"])
    def test_diagram(self, spoiled, fmt):
        diagram = spoiled.post(f"{API}/diagrams", json={"name": "d"})
        assert diagram.status_code == 201, diagram.text

        response = spoiled.get(f"{API}/diagrams/{diagram.json()['id']}/export", params={"format": fmt})

        assert response.status_code == 200, response.text
        if fmt == "vsdx":
            _assert_xml_parts_are_valid(response.content)
        else:
            ET.fromstring(response.content)


def test_restore_from_snapshot_cleans_old_values(client, db_session):
    device = client.post(DEVICES, json=_device_body(client, system_name="core")).json()
    table = Base.metadata.tables["physical_devices"]
    db_session.execute(table.update().where(table.c.id == device["id"]).values(system_name=f"core{DIRTY}sw"))
    db_session.commit()
    db_session.expire_all()
    assert client.delete(f"{DEVICES}/{device['id']}").status_code == 200
    entries = client.get(f"{API}/audit-log", params={"action": "DELETE"}).json()["items"]
    entry_id = next(item["id"] for item in entries if item["has_snapshot"])

    assert client.post(f"{API}/audit-log/{entry_id}/restore").status_code == 200

    assert client.get(f"{DEVICES}/{device['id']}").json()["system_name"] == "core sw"


def test_migration_cleans_stored_rows_and_keeps_unique_values_distinct(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    migrate(url, "a9c4e7b12d58")
    engine = sa.create_engine(url)
    with engine.begin() as connection:
        insert_row(connection, "manufacturers", name="Acme")
        twin = insert_row(connection, "manufacturers", name="Ac\x01me")
        report = insert_row(connection, "report_templates", name="r\x0b1", format="xlsx", config='{"title": "a\\u000bb"}')

    migrate(url)

    with engine.connect() as connection:
        assert connection.execute(sa.text("SELECT name FROM manufacturers WHERE id = :id"), {"id": twin}).scalar() == "Acme (2)"
        name, config = connection.execute(sa.text("SELECT name, config FROM report_templates WHERE id = :id"), {"id": report}).one()
    engine.dispose()
    assert name == "r 1"
    assert json.loads(config) == {"title": "a b"}
