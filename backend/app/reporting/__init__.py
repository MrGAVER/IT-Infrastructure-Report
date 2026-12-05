"""Регламентированный отчёт реестра (Excel, четыре листа) и данные, из которых его собирают.

Раньше это был один файл на тысячу строк: загрузка данных, подписи, раскладка по листам и сборка книги, а данные между шагами
передавались в динамическом контейнере с шестью десятками атрибутов (код-ревью main от 02.12.2026, п. 4). Теперь пакет разбит по
ответственности, а состав данных описан типизированным ReportData:

* `data`              — ReportData и шаги загрузки (load_report_data): единственное место, где данные читаются из БД;
* `labels`            — подписи и форматы значений, общие для листов (склейка значений, ОС, открытые порты);
* `headers`           — заголовки четырёх листов (HEADERS1…4);
* `workbook`          — оформление листа (шапка, выравнивание, ширина колонок);
* `sheet_is`          — лист «Перечень ИС»;
* `sheet_devices`     — лист «Инвентаризац. физ. устройств ИС»;
* `sheet_connections` — лист «Организация подключений» (самый большой: строки по портам и их соседям);
* `sheet_vms`         — лист «Организация управления ВМ»;
* `build`             — сборка книги: четыре листа, оформление, файл.

Зависимости идут в одну сторону: build → листы → labels/data → models; листы друг от друга не зависят. Конструктор отчётов
(services/report_registry_rows.py) и структурное приложение (services/structural_appendix.py) берут данные и значения строк отсюда же,
поэтому регламентированный отчёт и его «точная» заготовка в конструкторе не могут разойтись.

Имена ниже — публичный контракт пакета для остального приложения; всё прочее — внутреннее дело модулей.
"""

from __future__ import annotations

from .build import build_report
from .data import ReportData, expand_structural_unit_ids, load_report_data
from .headers import HEADERS1, HEADERS2, HEADERS3, HEADERS4
from .labels import open_ports_by_number
from .sheet_connections import connection_row_values_list, connection_rows_by_device
from .sheet_devices import device_row_values
from .sheet_is import is_row_values
from .sheet_vms import vm_row_values

__all__ = [
    "HEADERS1",
    "HEADERS2",
    "HEADERS3",
    "HEADERS4",
    "ReportData",
    "build_report",
    "connection_row_values_list",
    "connection_rows_by_device",
    "device_row_values",
    "expand_structural_unit_ids",
    "is_row_values",
    "load_report_data",
    "open_ports_by_number",
    "vm_row_values",
]
