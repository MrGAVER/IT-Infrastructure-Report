"""Лист «Инвентаризац. физ. устройств ИС»: значения строки и заполнение листа."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from openpyxl.worksheet.worksheet import Worksheet

from ..models import DeviceInterface, PhysicalDevice
from ..services.computed import device_management_ports_and_ips
from ..services.excel_safety import append_safe_row

from .data import ReportData
from .labels import device_os_label, interface_port_count_label, join_values


def _name_of(registry: Mapping[Any, Any], key: Any, attribute: str = "name") -> Any:
    """Атрибут записи справочника по ключу; пустая строка, если ключ не задан или записи в справочнике нет."""
    record = registry.get(key)
    return getattr(record, attribute) if record else ""


def _management_ports_and_ips(dev: PhysicalDevice, all_ifaces: list[DeviceInterface], d: ReportData) -> tuple[str, str]:
    """Порты и IP управления устройства одной строкой каждый: порты с ролью «Управление», VLAN и подинтерфейсы управления."""
    mgmt_ifaces = [i for i in all_ifaces if i.is_management]
    mgmt_vlan = [x for x in d.device_vlan_by_device.get(dev.id, []) if x.is_management]
    mgmt_subs = [x for x in d.subs_by_device.get(dev.id, []) if x.is_management]
    port_names, ip_values = device_management_ports_and_ips(
        mgmt_ifaces,
        d.ips_by_iface,
        mgmt_vlan,
        d.vlan_map,
        vlan_label_with_name=False,
        management_subinterfaces=mgmt_subs,
        ips_by_subinterface=d.ips_by_sub,
        port_name_by_id={i.id: i.name for i in all_ifaces},
    )
    return join_values(port_names), join_values(ip_values)


def device_row_values(dev: PhysicalDevice, d: ReportData) -> list[Any]:
    """Значения одной строки листа 'Инвентаризац. физ. устройств ИС' (без №) — см. is_row_values
    про переиспользование в конструкторе отчётов."""
    all_ifaces = d.ifaces_by_device.get(dev.id, [])
    mgmt_ports, mgmt_ips = _management_ports_and_ips(dev, all_ifaces, d)
    return [
        _name_of(d.manufacturers, dev.manufacturer_id),
        _name_of(d.models, dev.model_id, "model"),
        dev.serial_number or "",
        dev.system_name or "",
        device_os_label(dev, d),
        mgmt_ports,
        mgmt_ips,
        "Да" if dev.siem_enabled else "Нет",
        interface_port_count_label(all_ifaces, d.interface_types),
        _name_of(d.buildings, dev.building_id, "address"),
        _name_of(d.buildings, dev.building_id),
        _name_of(d.rooms, dev.room_id),
    ]


def populate_sheet2(ws2: Worksheet, d: ReportData) -> None:
    """Лист 'Инвентаризац. физ. устройств ИС': одна строка на физическое устройство."""
    for n, dev in enumerate(d.devices, 1):
        append_safe_row(ws2, [n, *device_row_values(dev, d)])
