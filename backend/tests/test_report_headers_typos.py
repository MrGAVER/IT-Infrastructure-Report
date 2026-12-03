"""Код-ревью main 2026-12-02, п. 11: в заголовках отчёта не должно быть опечаток.

Заголовки читает заказчик и проверяющие. Тест ловит три класса ошибок: известные слова с опечатками, слова со смесью
латиницы и кириллицы (визуально неотличимы, но ломают поиск и сверку) и лишние пробелы вокруг знаков препинания.

Запуск: pytest backend/tests/test_report_headers_typos.py -v
"""

from __future__ import annotations

import re

import pytest

from app.reporting import HEADERS1, HEADERS2, HEADERS3, HEADERS4

ALL_HEADERS = [(name, text) for name, headers in (("1", HEADERS1), ("2", HEADERS2), ("3", HEADERS3), ("4", HEADERS4)) for text in headers]

KNOWN_TYPOS = ("подситем", "ситема", "взаимодейтсв", "управлем", "ситемн")
CYRILLIC = re.compile("[А-Яа-яЁё]")
LATIN = re.compile("[A-Za-z]")


@pytest.mark.parametrize(("sheet", "text"), ALL_HEADERS, ids=[f"лист{n}-{i}" for i, (n, _) in enumerate(ALL_HEADERS)])
class TestHeaderText:
    def test_no_known_typos(self, sheet, text):
        lowered = text.casefold()
        assert not [typo for typo in KNOWN_TYPOS if typo in lowered], text

    def test_no_word_mixes_latin_and_cyrillic(self, sheet, text):
        mixed = [word for word in re.findall(r"\w+", text) if CYRILLIC.search(word) and LATIN.search(word)]
        assert mixed == [], text

    def test_no_stray_spaces(self, sheet, text):
        assert not re.search(r"\s{2,}|\s[,.;:)]|\(\s", text), text
