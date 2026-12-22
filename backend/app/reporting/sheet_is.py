"""Лист «Перечень ИС»: значения строки и заполнение листа."""

from __future__ import annotations

from typing import Any

from openpyxl.worksheet.worksheet import Worksheet

from ..models import InformationSystem
from ..services.computed import ip_label
from ..services.device_label import device_label
from ..services.excel_safety import append_safe_row

from .data import is_source_links, ReportData
from .labels import join_values, lookup, yes_no


def _is_equipment_labels(linked_devices: list, linked_vms: list, linked_containers: list, placements: list, d: ReportData) -> list:
    """Оборудование ИС: устройства (каждое — с установленным ПО), ВМ, контейнеры и площадки размещения."""
    labels = []
    for dev in linked_devices:
        labels.append(device_label(dev))
        labels += [f"ПО: {s.name}" for s in d.software_by_device.get(dev.id, [])]
    labels += [f"VM: {v.name}" for v in linked_vms]
    labels += [f"Контейнер: {c.name}" for c in linked_containers]
    labels += [d.placement_assets[x.placement_asset_id].name for x in placements if x.placement_asset_id in d.placement_assets]
    return labels


def _is_protocol_label(protocol: Any, d: ReportData) -> str:
    cat = d.protocol_catalog.get(protocol.protocol_catalog_id)
    proto = cat.protocol_type if cat else ""
    port = cat.port if cat else None
    desc = join_values([cat.description if cat else None, protocol.description])
    return join_values([f"{proto}/{port}" if port else proto, desc])


def _is_physical_devices(linked_devices: list, linked_vms: list, d: ReportData) -> list:
    """Физические устройства ИС: связанные напрямую, затем (без повторов) хосты её виртуальных машин."""
    devices = linked_devices[:]
    for v in linked_vms:
        host = d.device_map.get(v.physical_device_id)
        if host is not None and host not in devices:
            devices.append(host)
    return devices


def _management_ip_labels(devices: list, d: ReportData) -> list:
    """IP управления устройств: адреса портов с ролью «Управление», затем адреса управляющих подинтерфейсов."""
    labels = []
    for dev in devices:
        labels += [
            ip_label(ip) for iface in d.ifaces_by_device.get(dev.id, []) if iface.is_management for ip in d.ips_by_iface.get(iface.id, [])
        ]
        # Управление может висеть на подинтерфейсе порта (например, Gi0/0.99) — его IP это тоже IP управления устройства.
        labels += [ip_label(ip) for sub in d.subs_by_device.get(dev.id, []) if sub.is_management for ip in d.ips_by_sub.get(sub.id, [])]
    return labels


def _text(value: str | None) -> str:
    """Текстовое поле строки отчёта: не заполнено — пустая строка, а не None."""
    return value or ""


def _support_names(obj: InformationSystem, d: ReportData) -> tuple[str, str]:
    """Организация технической поддержки и способ её оказания; пустые строки, если справочная запись не выбрана."""
    support = lookup(d.support_map, obj.support_organization_id)
    method = lookup(d.support_methods, obj.support_method_id)
    return (support.name if support else ""), (method.name if method else "")


def _is_departments_text(obj: InformationSystem, d: ReportData) -> str:
    return join_values([d.dep_map[x.department_id].name for x in d.dep_by_is[obj.id] if x.department_id in d.dep_map])


def _is_crypto_text(obj: InformationSystem, d: ReportData) -> str:
    means = lookup(d.crypto_means, obj.crypto_protection_description_id)
    return join_values([yes_no(obj.crypto_protection_enabled), means.name if means else None])


def is_row_values(obj: InformationSystem, d: ReportData) -> list[Any]:
    """Значения одной строки листа 'Перечень ИС' (без №) — вынесено из populate_sheet1, чтобы эту
    же логику мог переиспользовать конструктор отчётов (services/report_registry_rows.py) без
    дублирования: расхождение между регламентированным отчётом и его "точной" заготовкой в
    конструкторе было бы куда хуже, чем общая функция.

    Столбцы не независимы (список ВМ и их IP входит сразу в несколько), поэтому строка собирается из общих
    промежуточных значений, а каждое составное значение — отдельной функцией выше."""
    source_rows = d.source_by_is[obj.id]
    linked_devices, linked_vms, linked_containers = is_source_links(obj, d)
    physical_devices = _is_physical_devices(linked_devices, linked_vms, d)
    vm_ips = [ip_label(ip) for v in linked_vms for ip in d.vmips_by_vm.get(v.id, [])]
    source_ips = [x.ip_address for src in source_rows for x in d.ips_by_source.get(src.id, [])]
    equipment = _is_equipment_labels(linked_devices, linked_vms, linked_containers, d.placement_by_is[obj.id], d)
    support, support_method = _support_names(obj, d)
    return [
        obj.name,
        _text(obj.description),
        _text(obj.purpose),
        _is_departments_text(obj, d),
        _text(obj.localization),
        join_values(equipment),
        join_values([_is_protocol_label(p, d) for p in d.protocol_by_is[obj.id]]),
        join_values(source_ips + vm_ips),
        _is_crypto_text(obj, d),
        yes_no(obj.siem_enabled),
        support,
        support_method,
        _text(obj.process_description),
        join_values([device_label(dev) for dev in physical_devices]),
        join_values(_management_ip_labels(physical_devices, d)),
        join_values([v.name for v in linked_vms] + [c.name for c in linked_containers]),
        join_values(vm_ips),
    ]


def populate_sheet1(ws1: Worksheet, d: ReportData) -> None:
    """Лист 'Перечень ИС': все привязанные источники плюс детали протоколов/IP."""
    for n, obj in enumerate(d.systems, 1):
        append_safe_row(ws1, [n, *is_row_values(obj, d)])
