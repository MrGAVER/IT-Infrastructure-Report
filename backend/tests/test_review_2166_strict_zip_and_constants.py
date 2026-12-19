"""Код-ревью 2.166.1, пп. 6 и 9: zip() без молчаливого усечения и неизменяемые константы-множества.

Запуск: pytest backend/tests/test_review_2166_strict_zip_and_constants.py -v
"""

from __future__ import annotations

import pytest

from app.constants import SourceType, UserRole
from app.services.report_registry_rows import _zip_fields


def test_zip_fields_pairs_names_with_values():
    assert _zip_fields(["a", "b"], [1, 2]) == {"a": 1, "b": 2}


@pytest.mark.parametrize("values", [[1], [1, 2, 3]])
def test_zip_fields_rejects_a_row_of_the_wrong_length(values):
    # Забыли значение (или поле) — колонка отчёта не должна молча пропасть или сместиться.
    with pytest.raises(ValueError):
        _zip_fields(["a", "b"], values)


@pytest.mark.parametrize("constant", [UserRole.ALL, SourceType.ALL])
def test_set_constants_are_immutable(constant):
    assert isinstance(constant, frozenset)
    with pytest.raises(AttributeError):
        constant.add("other")  # type: ignore[attr-defined]


def test_the_constants_keep_their_members():
    assert UserRole.ALL == {UserRole.ADMIN, UserRole.VIEWER}
    assert SourceType.ALL == {SourceType.MANUAL, SourceType.DEVICE, SourceType.VM, SourceType.CONTAINER}
