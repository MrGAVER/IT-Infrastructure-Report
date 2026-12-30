"""Лист «Организация подключений»: сборка строк по портам и заполнение листа."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from openpyxl.worksheet.worksheet import Worksheet

from ..models import ConnectionType, DeviceInterface, PhysicalDevice
from ..services.computed import device_management_ports_and_ips, ip_label, port_label_with_subinterfaces, subinterface_ip_values
from ..services.excel_safety import append_safe_row

from .data import ReportData
from .labels import device_os_label, join_values, open_port_label


class _ConnectionRows:
    """Сборщик строк листа 'Организация подключений' по загруженным данным `d`.

    Каждый физический порт должен попасть в отчёт: подключённые порты показывают оба конца связи (своё устройство и
    соседа), неподключённые получают собственную строку, но порты одного устройства без подключения с одинаковой
    «подписью» IP (в том числе «без IP») могут быть сгруппированы в одну строку, а не выводиться по строке на порт.

    Подинтерфейсы порта выводятся ВНУТРИ строки порта, а не отдельными строками: подпись порта, IP, открытые
    порты, VLAN и назначение собираются из самого порта и его подинтерфейсов (шапка колонки «Номер физического
    или логического порта» это допускает). Данные подинтерфейса помечаются его именем."""

    # Текст в колонках IP, когда у порта (или у соседа) адреса нет. Остальные пустые ячейки строки позже заменяются на «-».
    NO_ADDRESS = "не назначен"

    def __init__(self, d: ReportData):
        self.d = d
        self._open_info_cache: dict = {}

    # --- сведения о порте --------------------------------------------------------------------------------------

    def open_info(self, iface_ids: Iterable[str]) -> tuple[str, str]:
        # п.1.4 (батч4): открытые порты теперь свойство КОНКРЕТНОГО интерфейса (порта), а не
        # всего устройства — раньше один и тот же список открытых портов устройства подставлялся
        # в КАЖДУЮ строку Листа 3 (на каждый порт), что было некорректно уже при более чем одном
        # порте на устройстве. iface_ids — кортеж id интерфейсов, формирующих одну строку отчёта
        # (обычно один, но для сгруппированных disconnected-строк — несколько, см.
        # disconnected_row). 'physical_device'-владение (см. OwnerType в constants.py) больше не
        # читается здесь намеренно — устаревшие записи, заведённые до этого фикса на устройствах
        # с несколькими портами, неоднозначны (неизвестно, какому порту принадлежат) и не
        # переносятся автоматически, см. докстринг миграции 20260911_ports_per_interface.
        key = tuple(sorted(iface_ids))
        if key in self._open_info_cache:
            return self._open_info_cache[key]
        d = self.d
        ports = [p for iid in iface_ids for p in d.open_ports_by_owner.get(("device_interface", iid), [])]
        # Подинтерфейсы порта выводятся внутри строки порта: открытые порты подинтерфейса — с его именем
        # («Gi0/0.10: TCP/443 HTTPS»), чтобы было видно, на каком логическом интерфейсе порт открыт.
        sub_ports = [
            (sub, p)
            for iid in iface_ids
            for sub in d.subs_by_iface.get(iid, [])
            for p in d.open_ports_by_owner.get(("device_subinterface", sub.id), [])
        ]
        open_text = join_values([open_port_label(p, d) for p in ports] + [f"{sub.name}: {open_port_label(p, d)}" for sub, p in sub_ports])
        proto_text = join_values(
            [
                d.protocol_catalog[p.protocol_catalog_id].protocol_type
                for p in ports + [p for _, p in sub_ports]
                if p.protocol_catalog_id in d.protocol_catalog
            ]
        )
        self._open_info_cache[key] = (open_text, proto_text)
        return open_text, proto_text

    def management_ips(self, device: PhysicalDevice) -> list[str]:
        """IP управления устройства: физические порты управления плюс управление через VLAN (в том числе подинтерфейсы)."""
        d = self.d
        mgmt_ifaces = [i for i in d.ifaces_by_device.get(device.id, []) if i.is_management]
        mgmt_vlan = [x for x in d.device_vlan_by_device.get(device.id, []) if x.is_management]
        mgmt_subs = [x for x in d.subs_by_device.get(device.id, []) if x.is_management]
        _, ip_values = device_management_ports_and_ips(
            mgmt_ifaces, d.ips_by_iface, mgmt_vlan, d.vlan_map, management_subinterfaces=mgmt_subs, ips_by_subinterface=d.ips_by_sub
        )
        return ip_values

    def port_label(self, iface: DeviceInterface) -> str:
        return port_label_with_subinterfaces(iface.name, self.d.subs_by_iface.get(iface.id, []), self.d.vlan_map)

    def port_ip_values(self, iface: DeviceInterface) -> list[str]:
        d = self.d
        return [ip_label(x) for x in d.ips_by_iface.get(iface.id, [])] + subinterface_ip_values(
            d.subs_by_iface.get(iface.id, []), d.ips_by_sub
        )

    def port_vlans(self, iface: DeviceInterface) -> list[Any]:
        """VLAN порта плюс VLAN его подинтерфейсов (без повторов): подинтерфейс на VLAN 10 — это VLAN 10 на линии."""
        d = self.d
        vlans = [v for v in d.vlan_by_iface.get(iface.id, []) if v]
        seen = {v.id for v in vlans}
        for sub in d.subs_by_iface.get(iface.id, []):
            vlan = d.vlan_map.get(sub.vlan_id)
            if vlan and vlan.id not in seen:
                seen.add(vlan.id)
                vlans.append(vlan)
        return vlans

    @staticmethod
    def link_purpose_label(iface: Any) -> str:  # порт или подинтерфейс: у обоих есть is_management и is_data_transfer
        mgmt = bool(iface.is_management)
        data = bool(iface.is_data_transfer)
        if mgmt and data:
            return "Управление активами, передача данных"
        if mgmt:
            return "Управление активами"
        if data:
            return "Передача данных"
        return "-"

    def purpose_text(self, iface: DeviceInterface) -> str:
        """Назначение порта; роли его подинтерфейсов — с именем подинтерфейса («Gi0/0.99: Управление активами»)."""
        parts = [self.link_purpose_label(iface)] + [
            f"{sub.name}: {self.link_purpose_label(sub)}"
            for sub in self.d.subs_by_iface.get(iface.id, [])
            if self.link_purpose_label(sub) != "-"
        ]
        return join_values([x for x in parts if x != "-"]) or "-"

    # --- ячейки строки -----------------------------------------------------------------------------------------

    def device_cells(self, device: PhysicalDevice) -> list[Any]:
        """Вид, серийный номер, системное имя и ОС устройства — одинаково для владельца строки и для соседа."""
        device_type = self.d.device_types.get(device.device_type_id)
        return [
            device_type.name if device_type else "",
            device.serial_number,
            device.system_name or "",
            device_os_label(device, self.d),
        ]

    def connected_row(
        self,
        own_iface: DeviceInterface,
        own_device: PhysicalDevice,
        neighbor_iface: DeviceInterface,
        neighbor_device: PhysicalDevice,
        connection_type: ConnectionType | None,
    ) -> list[Any]:
        own_ips = join_values(self.port_ip_values(own_iface))
        neighbor_mgmt_ips = self.management_ips(neighbor_device)
        neighbor_ips = join_values(neighbor_mgmt_ips if neighbor_mgmt_ips else self.port_ip_values(neighbor_iface))
        open_text, proto_text = self.open_info((own_iface.id,))
        own_vlans = self.port_vlans(own_iface)
        vlan_rows = own_vlans if own_vlans else self.port_vlans(neighbor_iface)
        return [
            0,
            *self.device_cells(own_device),
            self.port_label(own_iface),
            own_ips or self.NO_ADDRESS,
            open_text,
            proto_text,
            join_values([str(v.vlan_id) for v in vlan_rows]),
            join_values([v.name for v in vlan_rows]),
            connection_type.name if connection_type else "",
            self.purpose_text(own_iface),
            *self.device_cells(neighbor_device),
            neighbor_ips or self.NO_ADDRESS,
        ]

    def disconnected_row(self, own_device: PhysicalDevice, iface_group: list[DeviceInterface]) -> list[Any]:
        own_ips = join_values([x for i in iface_group for x in self.port_ip_values(i)])
        open_text, proto_text = self.open_info(tuple(i.id for i in iface_group))
        own_vlans = [v for i in iface_group for v in self.port_vlans(i)]
        purposes = join_values([self.purpose_text(i) for i in iface_group if self.purpose_text(i) != "-"]) or "-"
        return [
            0,
            *self.device_cells(own_device),
            join_values([self.port_label(i) for i in iface_group]),
            own_ips or self.NO_ADDRESS,
            open_text,
            proto_text,
            join_values([str(v.vlan_id) for v in own_vlans]),
            join_values([v.name for v in own_vlans]),
            "",
            purposes,
            "",
            "",
            "",
            "",
            "",
        ]

    # --- набор строк -------------------------------------------------------------------------------------------

    def connected_rows(self) -> tuple[list, set]:
        """Пары (устройство-владелец, строка) по подключениям и id портов, у которых есть подключение."""
        d = self.d
        pending: list = []
        connected_iface_ids: set = set()
        allowed = d.allowed_device_ids
        for c in d.conns:
            src = d.iface_map.get(c.source_interface_id)
            dst = d.iface_map.get(c.destination_interface_id)
            if not src or not dst:
                continue
            sd = d.device_map.get(src.physical_device_id)
            dd = d.device_map.get(dst.physical_device_id)
            if not sd or not dd:
                continue
            ct = d.connection_types.get(c.connection_type_id)
            connected_iface_ids.update((src.id, dst.id))
            # Каждая сторона связи попадает в отчёт независимо от другой: при активном фильтре по
            # структурным единицам сосед вне выбранных единиц по-прежнему показывается как контекст
            # порта устройства ИЗ единицы (см. d.allowed_device_ids), но не получает собственную строку.
            if allowed is None or sd.id in allowed:
                pending.append((sd, self.connected_row(src, sd, dst, dd, ct)))
            if allowed is None or dd.id in allowed:
                pending.append((dd, self.connected_row(dst, dd, src, sd, ct)))
        return pending, connected_iface_ids

    def disconnected_rows(self, connected_iface_ids: set) -> list:
        """Пары (устройство, строка) по портам без подключения; порты устройства с одинаковой «подписью IP» — одной строкой."""
        d = self.d
        pending: list = []
        for dev in d.devices:
            own_ifaces = [i for i in d.ifaces_by_device.get(dev.id, []) if i.id not in connected_iface_ids]
            groups = defaultdict(list)
            for i in own_ifaces:
                # Порт с подинтерфейсами не склеивается с другими портами по совпавшей «подписи IP»: у каждого свой набор
                # подинтерфейсов, и объединённая строка потеряла бы, чьи они.
                key = (i.id,) if d.subs_by_iface.get(i.id) else tuple(sorted(ip_label(x) for x in d.ips_by_iface.get(i.id, [])))
                groups[key].append(i)
            pending.extend((dev, self.disconnected_row(dev, iface_group)) for iface_group in groups.values())
        return pending

    def numbered_rows(self) -> list:
        pending, connected_iface_ids = self.connected_rows()
        pending += self.disconnected_rows(connected_iface_ids)
        # Строки идут подряд по «своему» устройству, а не вперемешку: сортировка устойчивая, поэтому внутри устройства
        # сохраняется порядок «сначала подключённые, потом неподключённые, по подключениям».
        device_order = {dev.id: idx for idx, dev in enumerate(self.d.devices)}
        pending.sort(key=lambda pair: device_order.get(pair[0].id, len(self.d.devices)))
        numbered = []
        for i, (dev, row) in enumerate(pending, 1):
            row = [cell if cell not in (None, "") else "-" for cell in row]
            row[0] = i
            numbered.append((dev.id, row))
        return numbered


def connection_rows_by_device(d: ReportData) -> list:
    """Пронумерованные строки листа 'Организация подключений' в виде пар (id устройства-владельца
    строки, строка); первый элемент каждой строки — №, как ждёт populate_sheet3. Строки одного
    устройства идут подряд (см. сортировку в _ConnectionRows.numbered_rows), поэтому по id устройства
    populate_sheet3 находит границы блока устройства на листе: сравнивать для этого значения колонок
    нельзя — пустые поля заменяются на "-", и два разных устройства без серийного номера и системного
    имени выглядели бы одним. Вынесено из populate_sheet3, см. is_row_values про переиспользование в
    конструкторе отчётов (он берёт строки без id устройства через connection_row_values_list)."""
    return _ConnectionRows(d).numbered_rows()


def connection_row_values_list(d: ReportData) -> list:
    """Пронумерованные строки листа 'Организация подключений' (первый элемент каждой строки — №)
    без привязки к устройству — контракт, на который опирается конструктор отчётов
    (services/report_registry_rows.py), поэтому форму результата менять нельзя."""
    return [row for _, row in connection_rows_by_device(d)]


# Колонки листа 'Организация подключений' (номера с 1), описывающие само устройство-владельца строки:
# вид, серийный номер, системное имя, ОС. У устройства с несколькими портами они повторяются в каждой
# строке порта, и в отчёте объединяются по вертикали на весь блок устройства.
SHEET3_DEVICE_COLUMNS = (2, 3, 4, 5)


def populate_sheet3(ws3: Worksheet, d: ReportData) -> list[Any]:
    """Лист 'Организация подключений': по строке на порт. Возвращает блоки строк листа — по одному
    на устройство, в виде (первая строка, последняя строка): по ним build_report объединяет данные
    устройства и обводит блок рамкой."""
    spans: list[Any] = []
    previous = object()
    for device_id, row in connection_rows_by_device(d):
        row_index = append_safe_row(ws3, row)
        if device_id == previous:
            spans[-1] = (spans[-1][0], row_index)
        else:
            spans.append((row_index, row_index))
            previous = device_id
    return spans
