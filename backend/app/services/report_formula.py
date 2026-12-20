"""Подстановка параметров запроса в формулы Excel ячеек отчёта (`kind == "formula"`).

Формулу пишет автор шаблона, поэтому защита от Formula Injection (`excel_safety`) к ней не применяется. Но значения `{{ключ}}` приходят
из тела запроса формирования отчёта, доступного роли viewer, — подставлять их в текст формулы как есть нельзя: значение
`5)+HYPERLINK(...)+SUM(A1` достроило бы чужую формулу. Поэтому параметр попадает в формулу только как литерал Excel, и границы
литералов определяются по тексту шаблона, до подстановки:

- вне строкового литерала шаблона: число (и строка из одних цифр) — числом, `true`/`false` — `TRUE`/`FALSE`, остальное — строкой в
  кавычках с удвоением `"`: `=SUM(A1:A{{n}})` при `n = 5` даёт `=SUM(A1:A5)`;
- внутри строкового литерала шаблона (`="Организация: {{org}}"`): значение с удвоенными `"` остаётся внутри того же литерала.

Excel не принимает в формуле строковый литерал длиннее 255 символов, поэтому длинное значение режется на части, соединённые `&`.
"""

from __future__ import annotations

import math
import re
from typing import Any

from .report_engine import _PARAM_TOKEN_RE, param_value

# Строковый литерал Excel (`""` внутри — экранированная кавычка) или плейсхолдер вне литерала. Разбор идёт по тексту шаблона один раз,
# поэтому подставленное значение уже не влияет на то, где проходят границы литералов.
_LITERAL_OR_TOKEN_RE = re.compile(r'"(?:[^"]|"")*"|\{\{\s*([\w.]+)\s*\}\}')
_PLAIN_NUMBER_RE = re.compile(r"-?[0-9]{1,15}(?:\.[0-9]{1,15})?")
EXCEL_LITERAL_MAX_LENGTH = 255
_CHUNK_LENGTH = 200  # с запасом от предела: части не зависят от того, как Excel считает длину букв вне BMP


def _quote(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def _chunks(text: str) -> list[str]:
    return [text[i : i + _CHUNK_LENGTH] for i in range(0, len(text), _CHUNK_LENGTH)] or [""]


def _is_plain_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(value)
    return isinstance(value, str) and _PLAIN_NUMBER_RE.fullmatch(value) is not None


def excel_literal(value: Any) -> str:
    """Значение как выражение Excel: число, `TRUE`/`FALSE` или строка в кавычках (длинная — `("…"&"…")`)."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if _is_plain_number(value):
        return repr(value) if isinstance(value, float) else str(value)
    parts = [_quote(chunk) for chunk in _chunks(str(value))]
    return parts[0] if len(parts) == 1 else "(" + "&".join(parts) + ")"


def _inside_literal(value: Any) -> str:
    """Значение внутри строкового литерала шаблона: одна часть вставляется как есть, длинное — через `"&"`."""
    chunks = [chunk.replace('"', '""') for chunk in _chunks(str(value))]
    return '"&"'.join(chunks)


def substitute_formula_params(text: str | None, params: dict[str, Any]) -> str:
    """Текст формулы с подставленными `{{ключ}}` — только литералами Excel (см. описание модуля)."""
    if not text:
        return ""

    def replace(match: re.Match[str]) -> str:
        if match.group(1) is None:  # строковый литерал шаблона: подставляем внутрь, не выходя за кавычки
            return _PARAM_TOKEN_RE.sub(lambda token: _inside_literal(param_value(token.group(1).strip(), params)), match.group(0))
        return excel_literal(param_value(match.group(1).strip(), params))

    return _LITERAL_OR_TOKEN_RE.sub(replace, text)
