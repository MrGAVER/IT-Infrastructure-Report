"""Код-ревью 2.166.1, п. 12: GET /api/v1/integrity перепроверяет уже сохранённые SVG-иконки серверной валидацией.

validate_svg_markup срабатывает только при записи. Иконки, сохранённые раньше (или в обход API), при чтении не проверялись, и другие
потребители API получили бы старую разметку как есть. Запись такой иконки здесь идёт напрямую в БД — в обход валидации.
Запуск: pytest backend/tests/test_review_2166_integrity_icons.py -v
"""

from __future__ import annotations

from app.models import DiagramIcon

GOOD = '<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'
BAD = '<svg onload="alert(1)"><rect width="10" height="10"/></svg>'


def _icon(db_session, name: str, markup: str) -> DiagramIcon:
    icon = DiagramIcon(name=name, svg_markup=markup)
    db_session.add(icon)
    db_session.commit()
    return icon


def test_a_registry_without_icon_problems_is_ok(client):
    body = client.get("/api/v1/integrity").json()
    assert body["ok"] is True
    assert body["invalid_icons"] == []
    assert body["total"] == 0


def test_a_valid_icon_is_not_reported(client, db_session):
    _icon(db_session, "good", GOOD)
    assert client.get("/api/v1/integrity").json()["invalid_icons"] == []


def test_a_stored_icon_that_fails_validation_is_reported(client, db_session):
    bad = _icon(db_session, "bad", BAD)
    _icon(db_session, "good", GOOD)

    body = client.get("/api/v1/integrity").json()

    assert body["ok"] is False
    assert body["total"] == 1
    assert body["orphans"] == []
    assert body["invalid_icons"] == [{"table": "diagram_icons", "id": bad.id, "name": "bad", "reason": "invalid_svg_markup"}]


def test_the_report_does_not_change_the_icons(client, db_session):
    bad = _icon(db_session, "bad", BAD)
    client.get("/api/v1/integrity")
    db_session.expire_all()
    assert db_session.get(DiagramIcon, bad.id).svg_markup == BAD  # диагностика только читает: чинит иконки человек
