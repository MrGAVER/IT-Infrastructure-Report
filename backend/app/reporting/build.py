"""Сборка книги регламентированного отчёта: четыре листа, оформление, сохранение файла."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from sqlalchemy.orm import Session

from ..services.computed import local_timestamp_suffix
from ..services.excel_layout import apply_sheet_layout

from .data import load_report_data
from .headers import HEADERS1, HEADERS2, HEADERS3, HEADERS4
from .sheet_connections import populate_sheet3, SHEET3_DEVICE_COLUMNS
from .sheet_devices import populate_sheet2
from .sheet_is import populate_sheet1
from .sheet_vms import populate_sheet4
from .workbook import finalize_sheet, setup_sheet


def build_report(session: Session, report_dir: Path, only_is: Optional[str] = None, structural_unit_ids: Optional[list] = None) -> Path:
    """structural_unit_ids — необязательный список id структурных единиц (см. models.StructuralUnit):
    если задан, все 4 листа ограничиваются оборудованием, размещённым в этих единицах (и их
    вложенных, см. expand_structural_unit_ids) — устройствами (лист 2), их портами/связями (лист 3,
    сосед показывается как контекст, даже если сам вне выбранных единиц), размещёнными на них ВМ
    (лист 4) и информационными системами, у которых есть хотя бы один такой физический источник
    (лист 1, см. _is_related_device_ids). None или пустой список — без ограничения (все устройства),
    как и раньше."""
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Перечень ИС"
    setup_sheet(ws1, HEADERS1)
    ws2 = wb.create_sheet("Инвентаризац. физ. устройств ИС")
    setup_sheet(ws2, HEADERS2)
    ws3 = wb.create_sheet("Организация подключений")
    setup_sheet(ws3, HEADERS3)
    ws4 = wb.create_sheet("Организация управления ВМ")
    setup_sheet(ws4, HEADERS4)

    # Реестр загружается пачками (по одному запросу на таблицу), а не по записи: так нет N+1 запросов, и всё,
    # что внесено в интерфейсе, попадает в отчёт.
    data = load_report_data(session, only_is, structural_unit_ids)

    populate_sheet1(ws1, data)
    populate_sheet2(ws2, data)
    device_spans = populate_sheet3(ws3, data)
    populate_sheet4(ws4, data)

    for ws in wb.worksheets:
        finalize_sheet(ws)

    # Оформление (см. services/excel_layout.py): шапка и каждая запись — ИС (лист 1), устройство
    # (лист 2), ВМ (лист 4) — обведены рамкой, шапка закреплена. На листе 3 запись — устройство с
    # несколькими строками портов: рамка вокруг всего блока устройства, данные самого устройства
    # (вид, серийный номер, имя, ОС) объединены по строкам блока. Оформление накладывается после
    # finalize_sheet: тот перебирает ячейки готового листа для выравнивания и ширины колонок.
    apply_sheet_layout(ws1)
    apply_sheet_layout(ws2)
    apply_sheet_layout(ws3, spans=device_spans, merge_columns=SHEET3_DEVICE_COLUMNS)
    apply_sheet_layout(ws4)
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"Инвентаризация_ИС_{local_timestamp_suffix()}.xlsx"
    wb.save(path)
    return path
