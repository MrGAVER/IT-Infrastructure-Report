"""Оформление листа книги: шапка и заключительный проход (выравнивание, ширина колонок, автофильтр)."""

from __future__ import annotations

from collections.abc import Sequence

from openpyxl.styles import Alignment
from openpyxl.worksheet.worksheet import Worksheet

from ..services.excel_layout import fit_sheet_size, style_header


def setup_sheet(ws: Worksheet, headers: Sequence[str]) -> None:
    ws.append(headers)
    style_header(ws)
    ws.freeze_panes = "A2"


def finalize_sheet(ws: Worksheet) -> None:
    # Данные — по верхнему краю с переносом. Шапку (строка 1) не трогаем: раньше общий проход затирал её
    # выравнивание по центру, заданное в setup_sheet, и все шапки оказывались прижаты к левому верхнему углу.
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    # Ширина колонок — по данным, а не по заголовку (заголовки до 300 символов раздували каждую колонку до
    # максимума), высота шапки — по реальному числу строк переноса: заголовки не обрезаются. См. excel_layout.
    fit_sheet_size(ws)
    if ws.max_row > 1:
        ws.auto_filter.ref = ws.dimensions
