"""Стоимость построения .xlsx растёт линейно: без обхода всех ячеек на строку и сравнения объединений каждого с каждым.

Запуск: pytest backend/tests/test_report_build_cost.py -v
"""

from __future__ import annotations

from deletion_world import API, create, first_id
from openpyxl import Workbook
from openpyxl.worksheet.cell_range import MultiCellRange
from openpyxl.worksheet.worksheet import Worksheet

from app.services.excel_layout import merge_disjoint
from app.services.excel_safety import append_safe_row


def test_appended_row_is_guarded_and_numbered_without_scanning_the_sheet(monkeypatch):
    sheet = Workbook().active
    sheet.append(["шапка"])
    monkeypatch.setattr(Worksheet, "max_row", property(lambda self: (_ for _ in ()).throw(AssertionError("max_row"))))

    row = append_safe_row(sheet, ["=1+1", "a\x01b", None])

    assert row == 2
    assert sheet.cell(2, 1).data_type == "s" and sheet.cell(2, 1).quotePrefix
    assert sheet.cell(2, 2).value == "ab"


def test_merge_disjoint_matches_openpyxl_without_comparing_ranges(monkeypatch):
    expected, actual = Workbook().active, Workbook().active
    for sheet in (expected, actual):
        for row in range(1, 7):
            sheet.append([row, row, row])
    spans = [(1, 2, 1, 1), (3, 6, 1, 1), (1, 6, 3, 3), (2, 3, 2, 2)]
    for first, last, left, right in spans:
        expected.merge_cells(start_row=first, end_row=last, start_column=left, end_column=right)
    monkeypatch.setattr(MultiCellRange, "add", lambda *a: (_ for _ in ()).throw(AssertionError("MultiCellRange.add")))

    for span in spans:
        merge_disjoint(actual, *span)

    assert {str(r) for r in actual.merged_cells.ranges} == {str(r) for r in expected.merged_cells.ranges}
    assert [[type(c).__name__ for c in row] for row in actual.iter_rows()] == [
        [type(c).__name__ for c in row] for row in expected.iter_rows()
    ]


def test_inventory_report_reads_max_row_independently_of_row_count(client, monkeypatch):
    calls = []
    original = Worksheet.max_row
    monkeypatch.setattr(Worksheet, "max_row", property(lambda self: calls.append(1) or original.fget(self)))
    kind = first_id(client, "device-types")

    def build(total: int, start: int) -> int:
        for index in range(start, total):
            device = create(client, "devices", device_type_id=kind, serial_number=f"S-{index}")
            create(client, "interfaces", physical_device_id=device["id"], name="eth0")
        calls.clear()
        assert client.post(f"{API}/reports/inventory").status_code == 200
        return len(calls)

    assert build(3, 0) == build(15, 3)
