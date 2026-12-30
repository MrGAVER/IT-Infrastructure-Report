"""Символы, недопустимые в XML, а значит и в .xlsx, .docx, .vsdx, .svg и .drawio: openpyxl и python-docx на них падают,
остальные форматы получаются повреждёнными. Табуляция и переводы строки допустимы и сохраняются.

Правило одно на проект: им пользуются разбор тела запроса, восстановление из аудита и генераторы файлов. Миграция
``b7d2f4a9c1e6`` держит собственную копию — миграции не зависят от кода приложения, который может измениться.

Пример: ``clean_text("core\\x0bsw\\x01")  # → "core sw"``
"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Any, Callable

# Управляющие C0 (кроме \t \n \r), одиночные суррогаты (не кодируются в UTF-8) и два «не-символа» плоскости BMP.
XML_FORBIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
# Разрыв строки из Word (Shift+Enter) и разрыв страницы разделяют слова — заменяются пробелом, остальное удаляется.
_SEPARATORS = str.maketrans({"\x0b": " ", "\x0c": " "})


def clean_text(value: str) -> str:
    """Строка без недопустимых символов; чистая строка возвращается тем же объектом."""
    if XML_FORBIDDEN.search(value) is None:
        return value
    return XML_FORBIDDEN.sub("", value.translate(_SEPARATORS))


def clean_tree(value: Any, *, keep: Callable[[str], bool] | None = None) -> Any:
    """Чистит все строки во вложенных dict/list и возвращает корень; контейнеры меняются на месте.

    Обход без рекурсии: глубину задаёт клиент. ``keep(key)`` — значения-строки под такими ключами не трогаются (пароли)."""
    if isinstance(value, str):
        return clean_text(value)
    stack: list[Any] = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            _clean_keys(node, [key for key in node if isinstance(key, str) and XML_FORBIDDEN.search(key)])
            items: Collection[tuple[Any, Any]] = node.items()
        elif isinstance(node, list):
            items = list(enumerate(node))
        else:
            continue
        for key, item in items:
            if not isinstance(item, str):
                stack.append(item)
            elif not (keep and isinstance(key, str) and keep(key)):
                node[key] = clean_text(item)  # ключ уже есть: размер словаря не меняется, обход items() не нарушается
    return value


def _clean_keys(node: dict[Any, Any], dirty: list[str]) -> None:
    for key in dirty:
        node[clean_text(key)] = node.pop(key)
