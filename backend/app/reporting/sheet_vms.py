"""Лист «Организация управления ВМ»: значения строки и заполнение листа."""

from __future__ import annotations

from typing import Any

from openpyxl.worksheet.worksheet import Worksheet

from ..models import VirtualMachine
from ..services.computed import ip_label
from ..services.device_label import device_label
from ..services.excel_safety import append_safe_row

from .data import ReportData
from .labels import join_values, lookup, open_port_label, open_ports_by_number, os_label


def vm_row_values(v: VirtualMachine, d: ReportData) -> list[Any]:
    """Значения одной строки листа 'Организация управления ВМ' — см. is_row_values про
    переиспользование в конструкторе отчётов. Хост/гипервизор берётся из ОС физического хоста;
    IP администрирования — все management-IP ВМ."""
    host = lookup(d.device_map, v.physical_device_id)
    hyp = (
        d.operating_systems.get(host.operating_system_id)
        if host and host.operating_system_id
        else lookup(d.operating_systems, v.hypervisor_os_id)
    )
    ips = d.vmips_by_vm.get(v.id, [])
    containers_for_vm = [c for c in d.containers if c.virtual_machine_id == v.id]
    openp = open_ports_by_number(d.open_ports_by_owner.get(("virtual_machine", v.id), []), d)
    admin_ips = join_values([ip_label(x) for x in ips if x.is_management])
    return [
        v.name,
        os_label(lookup(d.operating_systems, v.operating_system_id)),
        join_values([c.name for c in containers_for_vm]),
        device_label(host),
        os_label(hyp),
        v.purpose or "",
        join_values([ip_label(x) for x in ips]),
        join_values([open_port_label(p, d) for p in openp]),
        admin_ips,
        join_values([s.name for s in d.software_by_vm.get(v.id, [])]),
    ]


def populate_sheet4(ws4: Worksheet, d: ReportData) -> None:
    """Лист 'Организация управления ВМ': хост/гипервизор берётся из ОС физического хоста;
    IP администрирования — все management-IP ВМ."""
    for v in d.vms:
        append_safe_row(ws4, vm_row_values(v, d))
