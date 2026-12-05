"""Лист «Инвентаризац. физ. устройств ИС»: значения строки и заполнение листа."""

from __future__ import annotations

from ..services.computed import device_management_ports_and_ips
from ..services.excel_safety import append_safe_row

from .data import ReportData
from .labels import device_os_label, interface_port_count_label, join_values


def device_row_values(dev, d: ReportData) -> list:
    """Значения одной строки листа 'Инвентаризац. физ. устройств ИС' (без №) — см. is_row_values
    про переиспользование в конструкторе отчётов."""
    all_ifaces = d.ifaces_by_device.get(dev.id, [])
    mgmt_ifaces = [i for i in all_ifaces if i.is_management]
    mgmt_vlan = [x for x in d.device_vlan_by_device.get(dev.id, []) if x.is_management]
    mgmt_subs = [x for x in d.subs_by_device.get(dev.id, []) if x.is_management]
    mgmt_port_names, mgmt_ip_values = device_management_ports_and_ips(
        mgmt_ifaces,
        d.ips_by_iface,
        mgmt_vlan,
        d.vlan_map,
        vlan_label_with_name=False,
        management_subinterfaces=mgmt_subs,
        ips_by_subinterface=d.ips_by_sub,
        port_name_by_id={i.id: i.name for i in all_ifaces},
    )
    mgmt_ports = join_values(mgmt_port_names)
    mgmt_ips = join_values(mgmt_ip_values)
    serial = dev.serial_number or ""
    sysname = dev.system_name or ""
    os_names = device_os_label(dev, d)
    manufacturer_names = d.manufacturers.get(dev.manufacturer_id).name if d.manufacturers.get(dev.manufacturer_id) else ""
    model_names = d.models.get(dev.model_id).model if d.models.get(dev.model_id) else ""
    addresses = d.buildings.get(dev.building_id).address if d.buildings.get(dev.building_id) else ""
    building_names = d.buildings.get(dev.building_id).name if d.buildings.get(dev.building_id) else ""
    room_names = d.rooms.get(dev.room_id).name if d.rooms.get(dev.room_id) else ""
    return [
        manufacturer_names,
        model_names,
        serial,
        sysname,
        os_names,
        mgmt_ports,
        mgmt_ips,
        "Да" if dev.siem_enabled else "Нет",
        interface_port_count_label(all_ifaces, d.interface_types),
        addresses,
        building_names,
        room_names,
    ]


def populate_sheet2(ws2, d: ReportData) -> None:
    """Лист 'Инвентаризац. физ. устройств ИС': одна строка на физическое устройство."""
    for n, dev in enumerate(d.devices, 1):
        append_safe_row(ws2, [n, *device_row_values(dev, d)])
