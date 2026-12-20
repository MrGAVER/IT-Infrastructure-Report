"""При формировании отчёта читаются только поля, перечисленные в метаданных сущности, а не любой атрибут объекта.

Допустимость поля проверялась только при сохранении шаблона (`validate_path`). Шаблон, правленный в БД вручную или оставшийся после
переименования поля, читал последний сегмент пути через `getattr(obj, name)`: путь `metadata` или `registry` отдавал служебный атрибут ORM,
а путь на удалённое поле молча давал пустое значение. Запуск: pytest backend/tests/test_report_resolve_known_fields.py -v
"""

from __future__ import annotations

import pytest
from app.models import VLANDomain
from app.services.report_engine import ReportContext, iter_report_rows, render_field
from app.services.report_meta import build_entity_metadata


@pytest.fixture()
def domain(db_session):
    row = VLANDomain(name="Кампус", description="основной", auto_sync=True)
    db_session.add(row)
    db_session.commit()
    return row


def _render(session, path: str) -> str:
    ctx = ReportContext(session)
    (row, _, _), *_ = iter_report_rows(ctx, "vlan-domains")
    return render_field(ctx, "vlan-domains", row, path, separator="; ", expand_relation=None, expand_obj=None)


def test_a_declared_field_is_read(db_session, domain):
    assert _render(db_session, "name") == "Кампус"
    assert _render(db_session, "description") == "основной"


@pytest.mark.parametrize("path", ["metadata", "registry", "__class__", "__dict__", "_sa_instance_state", "no_such_field"])
def test_an_attribute_that_is_not_a_declared_field_gives_an_empty_value(db_session, domain, path):
    assert _render(db_session, path) == ""


def test_a_hidden_column_is_not_readable_even_though_it_exists_on_the_model(db_session, domain):
    assert "created_at" not in {f["name"] for f in build_entity_metadata()["vlan-domains"]["fields"]}
    assert hasattr(domain, "created_at")
    assert _render(db_session, "created_at") == ""


def test_the_last_segment_of_a_related_path_is_checked_too(db_session, domain):
    meta = build_entity_metadata()
    relation = next(iter(meta["vlan-domains"]["to_many"]))
    assert relation  # у домена есть хотя бы одна обратная связь «многие»
    assert _render(db_session, f"{relation}[].metadata") == ""


def test_every_entity_lists_its_field_names_for_the_check():
    for key, info in build_entity_metadata().items():
        assert info["field_names"] == frozenset(f["name"] for f in info["fields"]), key
