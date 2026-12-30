"""Защита от Excel Formula Injection.

reporting/ (`ws.append(...)` в populate_sheet1..4), services/audit_export.py и services/report_grid.py
(`xl_cell.value = ...`) записывают пользовательские текстовые поля в ячейки openpyxl. openpyxl автоматически
помечает строку, начинающуюся с «=», тегом <f> (формула) в итоговом .xlsx: пользователь с правом записи может внести
в имя устройства/ИС/примечание значение вида "=HYPERLINK(...)", а получатель отчёта (часто с более высокими правами)
выполнит эту формулу, просто открыв файл в Excel.

Защита делается на уровне ячейки, а не правкой значения: дописанный апостроф был бы обычным символом и виден в Excel.
Значение остаётся как есть, а ячейка

  • получает тип «строка» (`data_type = "s"`): значение хранится как текст, формулой <f> оно не станет;
  • получает стилевой признак `quotePrefix` — тот самый «невидимый апостроф» Excel: текст показывается без апострофа, а если
    пользователь позже отредактирует ячейку (F2 → Enter), Excel не превратит её в формулу.

Единая точка защиты для всех генераторов отчётов — правило одно на проект, а не по копии в каждом.
"""

from __future__ import annotations

from typing import Any

from openpyxl.cell import WriteOnlyCell

from .text_safety import clean_text

# «=», «+», «-», «@» — ведущие символы, которые Excel трактует как начало формулы; табуляция и возврат каретки — по
# рекомендации OWASP: Excel отбрасывает их перед разбором, и "\t=cmd|..." иначе проходил бы мимо проверки.
_FORMULA_TRIGGER_CHARS = ("=", "+", "-", "@", "\t", "\r")

# Исключение: одиночный "-" (без ничего после) — не пользовательский ввод, а зарезервированный по всему проекту
# плейсхолдер "нет данных" (reporting/sheet_connections.py:_ConnectionRows, connection_row_values_list и т.п.). Формулой одиночный
# дефис быть не может, а признак на каждой пустой ячейке только раздул бы стили. Любая строка вида "-что-то"
# (потенциальный payload вроде "-2+3+cmd|...") по-прежнему защищается.
_SAFE_PLACEHOLDER = "-"


def needs_text_guard(value: Any) -> bool:
    """Строка, которую Excel мог бы принять за формулу. Нестроковые значения (числа, None, даты) формулой стать не могут."""
    return isinstance(value, str) and value != _SAFE_PLACEHOLDER and value.startswith(_FORMULA_TRIGGER_CHARS)


def guard_text_cell(cell: Any) -> None:
    """Делает ячейку openpyxl (обычную или WriteOnlyCell) текстовой, если её значение похоже на формулу.

    Вызывать ПОСЛЕ присвоения значения: именно при присвоении openpyxl выбирает тип ячейки. Остальные ячейки не
    затрагиваются. Не использовать для ячеек, где формула задумана автором (kind == "formula" в report_grid)."""
    if needs_text_guard(cell.value):
        cell.data_type = "s"
        cell.quotePrefix = True


def excel_value(value: Any) -> Any:
    """Значение для ячейки: из строк убраны символы, на которых openpyxl падает (services/text_safety)."""
    return clean_text(value) if isinstance(value, str) else value


def append_safe_row(worksheet: Any, row: list[Any]) -> int:
    """Добавляет непустую строку с очисткой и защитой каждой ячейки и возвращает её номер. Только обычный лист
    (для write-only — excel_value и guard_text_cell на WriteOnlyCell).

    Ячейки защищаются до append(): номер строки берётся у самой ячейки, а не из ``max_row``, который обходит все ячейки листа
    и на каждой строке делал построение квадратичным."""
    if not row:
        raise ValueError("append_safe_row: пустую строку добавлять нечем")
    cells = [WriteOnlyCell(worksheet, value=excel_value(value)) for value in row]
    for cell in cells:
        guard_text_cell(cell)
    worksheet.append(cells)
    return int(cells[0].row)
