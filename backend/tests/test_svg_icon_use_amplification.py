"""SVG-иконка не может размножать себя через `<use>`: число `<use>` ограничено, а цель `<use>` не содержит других `<use>`.

Длина, глубина и число элементов уже ограничены, но стоимость отрисовки — нет: цепочка `<use>` → `<g>` с `<use>` порождала экспоненциальное
число экземпляров («billion laughs» для SVG), и небольшая иконка подвешивала вкладку каждого, кто открыл диаграмму. Запуск:
pytest backend/tests/test_svg_icon_use_amplification.py -v
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.constants import MAX_SVG_USE_ELEMENTS
from app.services.diagram_icons import validate_svg_markup


def _rejected(markup: str) -> str:
    with pytest.raises(HTTPException) as caught:
        validate_svg_markup(markup)
    assert caught.value.status_code == 422
    return str(caught.value.detail)


def _bomb(levels: int = 6, fan_out: int = 10) -> str:
    """Как в замечании: `levels` уровней по `fan_out` ссылок `<use>` на предыдущий уровень — порядка fan_out**levels отрисованных <rect>."""
    parts = ['<defs><g id="l0"><rect width="1" height="1"/></g>']
    for level in range(1, levels):
        parts.append(f'<g id="l{level}">' + f'<use href="#l{level - 1}"/>' * fan_out + "</g>")
    parts.append("</defs>" + f'<use href="#l{levels - 1}"/>')
    return "<svg>" + "".join(parts) + "</svg>"


def test_the_bomb_from_the_review_is_small_but_rejected():
    markup = _bomb()
    assert len(markup) < 2000  # именно в этом и опасность: разметка короткая, а отрисовка — порядка 10**6 элементов
    message = _rejected(markup)
    assert "<use>" in message


def test_use_pointing_at_an_element_with_another_use_is_rejected():
    markup = '<svg><defs><g id="a"><use href="#b"/></g><rect id="b" width="1" height="1"/></defs><use href="#a"/></svg>'
    assert "содержащий другой <use>" in _rejected(markup)


def test_use_pointing_at_another_use_is_rejected():
    markup = '<svg><defs><rect id="r" width="1" height="1"/><use id="u" href="#r"/></defs><use href="#u"/></svg>'
    assert "<use>" in _rejected(markup)


def test_use_pointing_at_its_own_ancestor_is_rejected():
    assert "<use>" in _rejected('<svg><g id="loop"><use href="#loop"/></g></svg>')


def test_xlink_href_is_checked_like_href():
    markup = '<svg><defs><g id="a"><use xlink:href="#b"/></g><rect id="b"/></defs><use xlink:href="#a"/></svg>'
    assert "<use>" in _rejected(markup)


def test_duplicate_id_cannot_hide_a_nested_use():
    """Браузер берёт первый элемент с таким id; проверка не должна смотреть только на последний."""
    markup = '<svg><g id="a"><use href="#b"/></g><rect id="b"/><rect id="a"/><use href="#a"/></svg>'
    assert "<use>" in _rejected(markup)


def test_use_count_at_the_limit_passes_and_one_more_is_rejected():
    rects = '<defs><rect id="r" width="1" height="1"/></defs>'
    validate_svg_markup("<svg>" + rects + '<use href="#r"/>' * MAX_SVG_USE_ELEMENTS + "</svg>")
    message = _rejected("<svg>" + rects + '<use href="#r"/>' * (MAX_SVG_USE_ELEMENTS + 1) + "</svg>")
    assert str(MAX_SVG_USE_ELEMENTS) in message


def test_ordinary_icon_with_reusable_shapes_passes():
    validate_svg_markup(
        '<svg viewBox="0 0 24 24"><defs><symbol id="dot"><circle r="2"/></symbol></defs>'
        '<use href="#dot" x="4" y="4"/><use href="#dot" x="12" y="4"/><use xlink:href="#dot" x="20" y="4"/></svg>'
    )


def test_use_without_a_target_inside_the_icon_is_allowed():
    """Ссылка на несуществующий id безвредна (клиент снимает такие ссылки), но число `<use>` всё равно считается."""
    validate_svg_markup('<svg><use href="#nothing"/></svg>')


@pytest.mark.parametrize("levels", range(2, 9))
@pytest.mark.parametrize("fan_out", [1, 2, 5, 12])
def test_any_layered_use_graph_is_rejected(levels, fan_out):
    _rejected(_bomb(levels, fan_out))


# --- уже сохранённые иконки: экспорт диаграммы не отдаёт их растеризатору ------------------------------------------------------------


def test_export_skips_a_stored_icon_that_amplifies_and_keeps_an_ordinary_one():
    from app.services.diagram_export import _standalone_custom_svg

    assert _standalone_custom_svg({"mode": "custom", "svg_markup": _bomb()}) is None
    ordinary = '<svg viewBox="0 0 24 24"><rect width="10" height="10"/></svg>'
    kept = _standalone_custom_svg({"mode": "custom", "svg_markup": ordinary})
    assert kept is not None and '<rect width="10" height="10"/>' in kept


def test_export_keeps_the_old_behaviour_for_markup_that_does_not_parse():
    from app.services.diagram_icons import has_use_amplification

    assert has_use_amplification("<svg><g></svg>") is False
