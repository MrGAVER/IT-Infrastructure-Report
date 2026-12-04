"""
Тесты на backend/app/reporting.py (генерация Excel-отчета).

Запуск:  python3 -m unittest discover -s backend/tests -v
Не требует установленных fastapi/sqlalchemy — использует mock_sqlalchemy.py.

Каждый тест соответствует конкретному дефекту, который был найден и исправлен в ходе разработки
(см. историю правок), чтобы такие регрессии больше не проходили незамеченными.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mock_sqlalchemy import FakeSession, empty_table, load_reporting_module
from xlsx_helpers import expanded_rows

import openpyxl


class ReportingTestCase(unittest.TestCase):
    def setUp(self):
        self.build_report, self.C = load_reporting_module()
        self.table = empty_table()

    def build(self, tmp_path: Path, only_is=None, structural_unit_ids=None):
        session = FakeSession(self.table)
        out = self.build_report(session, tmp_path, only_is, structural_unit_ids)
        return openpyxl.load_workbook(out)

    def sheet_rows(self, wb, name):
        # Объединённые ячейки (данные устройства на листе 3) раскрываются в значения каждой строки.
        return expanded_rows(wb[name])

    def col_index(self, header, substring):
        for i, h in enumerate(header):
            if h and substring in h:
                return i
        raise AssertionError(f"колонка с подстрокой {substring!r} не найдена среди заголовков: {header}")


class Sheet1InformationSystems(ReportingTestCase):
    """Лист 'Перечень ИС'."""

    def test_departments_column_is_filled_from_isdepartment(self):
        C = self.C
        dep = C["Department"](id="dep1", name="Бухгалтерия")
        isys = C["InformationSystem"](id="is1", name="ИС", crypto_protection_enabled=False)
        isdep = C["ISDepartment"](id="isd1", information_system_id="is1", department_id="dep1")
        self.table.update(
            {
                "InformationSystem": [isys],
                "Department": [dep],
                "ISDepartment": [isdep],
            }
        )
        wb = self.build(Path("/tmp/test_reports_1"))
        rows = self.sheet_rows(wb, "Перечень ИС")
        self.assertEqual(rows[1][4], "Бухгалтерия")

    def test_interaction_ip_excludes_physical_server_ip_but_includes_vm_ip(self):
        """Регрессия: раньше IP физического сервера ошибочно попадал в столбец IP ИС."""
        C = self.C
        dev = C["PhysicalDevice"](id="d1", serial_number="SN1")
        iface = C["DeviceInterface"](id="if1", physical_device_id="d1", is_management=True)
        dev_ip = C["IPAddress"](id="ip1", owner_type="device_interface", owner_id="if1", ip_address="10.0.0.5", prefix_length=24)
        vm = C["VirtualMachine"](id="v1", name="VM1", physical_device_id="d1", purpose="")
        vm_ip = C["IPAddress"](
            id="vip1", owner_type="virtual_machine", owner_id="v1", ip_address="10.0.1.5", prefix_length=24, is_management=True
        )
        isys = C["InformationSystem"](id="is1", name="ИС", crypto_protection_enabled=False)
        src_dev = C["InformationSystemSource"](id="src1", information_system_id="is1", source_type="device", owner_id="d1")
        src_vm = C["InformationSystemSource"](id="src2", information_system_id="is1", source_type="vm", owner_id="v1")
        self.table.update(
            {
                "InformationSystem": [isys],
                "PhysicalDevice": [dev],
                "DeviceInterface": [iface],
                "IPAddress": [dev_ip, vm_ip],
                "VirtualMachine": [vm],
                "InformationSystemSource": [src_dev, src_vm],
            }
        )
        wb = self.build(Path("/tmp/test_reports_2"))
        rows = self.sheet_rows(wb, "Перечень ИС")
        ip_col = rows[1][8]
        self.assertNotIn("10.0.0.5", ip_col or "")
        self.assertIn("10.0.1.5", ip_col or "")

    def test_unified_sources_do_not_duplicate_equipment(self):
        """Оборудование, привязанное через unified-источник, не должно задваиваться в столбце."""
        C = self.C
        dev = C["PhysicalDevice"](id="d1", serial_number="SN1", system_name="NEW-SRV")
        isys = C["InformationSystem"](id="is1", name="ИС", crypto_protection_enabled=False)
        src = C["InformationSystemSource"](id="src1", information_system_id="is1", source_type="device", owner_id="d1", role="server")
        self.table.update(
            {
                "InformationSystem": [isys],
                "PhysicalDevice": [dev],
                "InformationSystemSource": [src],
            }
        )
        wb = self.build(Path("/tmp/test_reports_12"))
        rows = self.sheet_rows(wb, "Перечень ИС")
        header = rows[0]
        equipment_idx = self.col_index(header, "Оборудование ООО")
        equipment_cell = rows[1][equipment_idx]
        self.assertIn("NEW-SRV", equipment_cell)
        self.assertEqual(equipment_cell.count("NEW-SRV"), 1)

    def test_crypto_column_includes_means_name_when_enabled(self):
        """Регрессия: столбец СКЗИ показывал только Да/Нет, наименование конкретного средства
        криптозащиты (crypto_protection_description_id) из БД в отчет не попадало."""
        C = self.C
        mean = C["CryptoProtectionMeans"](id="cm1", name="КриптоПро CSP 5.0")
        isys = C["InformationSystem"](id="is1", name="ИС", crypto_protection_enabled=True, crypto_protection_description_id="cm1")
        self.table.update({"InformationSystem": [isys], "CryptoProtectionMeans": [mean]})
        wb = self.build(Path("/tmp/test_reports_13"))
        rows = self.sheet_rows(wb, "Перечень ИС")
        header = rows[0]
        crypto_idx = self.col_index(header, "криптографической защиты")
        crypto_cell = rows[1][crypto_idx]
        self.assertIn("Да", crypto_cell)
        self.assertIn("КриптоПро CSP 5.0", crypto_cell)

    def test_crypto_column_shows_no_when_disabled(self):
        C = self.C
        isys = C["InformationSystem"](id="is1", name="ИС", crypto_protection_enabled=False)
        self.table.update({"InformationSystem": [isys]})
        wb = self.build(Path("/tmp/test_reports_14"))
        rows = self.sheet_rows(wb, "Перечень ИС")
        header = rows[0]
        crypto_idx = self.col_index(header, "криптографической защиты")
        self.assertEqual(rows[1][crypto_idx], "Нет")

    def test_information_system_name_starting_with_equals_is_escaped(self):
        """Код-ревью п.3.2 (Excel Formula Injection): имя ИС вида "=HYPERLINK(...)" не должно
        попасть в .xlsx как формула: ячейка текстовая (без <f>), значение без апострофа, невидимый апостроф Excel — quotePrefix."""
        C = self.C
        isys = C["InformationSystem"](id="is1", name='=HYPERLINK("http://evil.example","клик")', crypto_protection_enabled=False)
        self.table.update({"InformationSystem": [isys]})
        wb = self.build(Path("/tmp/test_reports_15"))
        rows = self.sheet_rows(wb, "Перечень ИС")
        self.assertEqual(rows[1][1], '=HYPERLINK("http://evil.example","клик")')
        cell = wb["Перечень ИС"].cell(row=2, column=2)
        self.assertEqual(cell.data_type, "s")
        self.assertTrue(cell.quotePrefix)


class Sheet2PhysicalDevices(ReportingTestCase):
    """Лист 'Инвентаризац. физ. устройств ИС'."""

    def test_no_device_kind_column(self):
        wb = self.build(Path("/tmp/test_reports_3"))
        headers = self.sheet_rows(wb, "Инвентаризац. физ. устройств ИС")[0]
        self.assertNotIn("Вид физического устройства", " ".join(h for h in headers if h))

    def test_os_version_uses_embedded_os(self):
        C = self.C
        emb = C["EmbeddedOperatingSystem"](id="eos1", name="iLO", version="2.44")
        dev = C["PhysicalDevice"](id="d1", serial_number="SN1", embedded_os_id="eos1")
        self.table.update({"PhysicalDevice": [dev], "EmbeddedOperatingSystem": [emb]})
        wb = self.build(Path("/tmp/test_reports_4"))
        rows = self.sheet_rows(wb, "Инвентаризац. физ. устройств ИС")
        header = rows[0]
        os_col_idx = header.index("Версия операционной системы физического устройства")
        self.assertIn("iLO", rows[1][os_col_idx])

    def test_os_name_and_version_joined_by_space_not_semicolon(self):
        """5.1: 'Huawei iBMC 6.73', а не 'Huawei iBMC; 6.73'."""
        C = self.C
        emb = C["EmbeddedOperatingSystem"](id="eos1", name="Huawei iBMC", version="6.73")
        dev = C["PhysicalDevice"](id="d1", serial_number="SN1", embedded_os_id="eos1")
        self.table.update({"PhysicalDevice": [dev], "EmbeddedOperatingSystem": [emb]})
        wb = self.build(Path("/tmp/test_reports_4b"))
        rows = self.sheet_rows(wb, "Инвентаризац. физ. устройств ИС")
        header = rows[0]
        os_col_idx = header.index("Версия операционной системы физического устройства")
        self.assertEqual(rows[1][os_col_idx], "Huawei iBMC 6.73")

    def _os_cell(self, tmp_name, *, operating_system_id, embedded_os_id):
        """Ячейка «Версия операционной системы физического устройства» листа 2 для одного устройства с заданными полями ОС."""
        C = self.C
        os_row = C["OperatingSystem"](id="os1", name="VMware ESXi", version="7.0")
        emb = C["EmbeddedOperatingSystem"](id="eos1", name="HPE iLO 4", version="2.82")
        dev = C["PhysicalDevice"](id="d1", serial_number="SN1", operating_system_id=operating_system_id, embedded_os_id=embedded_os_id)
        self.table.update({"PhysicalDevice": [dev], "OperatingSystem": [os_row], "EmbeddedOperatingSystem": [emb]})
        rows = self.sheet_rows(self.build(Path(f"/tmp/{tmp_name}")), "Инвентаризац. физ. устройств ИС")
        return rows[1][rows[0].index("Версия операционной системы физического устройства")]

    def test_os_version_shows_both_with_labels_when_os_and_embedded_os_are_filled(self):
        """«Операционная система» и «Встроенная ОС» заполнены одновременно — в ячейке обе с пометками (сначала ОС, затем встроенная)."""
        self.assertEqual(
            self._os_cell("test_reports_os_both", operating_system_id="os1", embedded_os_id="eos1"),
            "ОС: VMware ESXi 7.0; Встроенная ОС: HPE iLO 4 2.82",
        )

    def test_os_version_embedded_only_has_no_label(self):
        self.assertEqual(self._os_cell("test_reports_os_emb", operating_system_id=None, embedded_os_id="eos1"), "HPE iLO 4 2.82")

    def test_os_version_regular_only_is_printed_without_label(self):
        """Заполнена лишь «Операционная система» — она выводится в отчёт (раньше такая ячейка была пустой)."""
        self.assertEqual(self._os_cell("test_reports_os_regular_only", operating_system_id="os1", embedded_os_id=None), "VMware ESXi 7.0")

    def test_os_version_is_empty_when_no_os_is_filled(self):
        self.assertFalse(self._os_cell("test_reports_os_none", operating_system_id=None, embedded_os_id=None))  # пустая ячейка

    def test_management_port_shows_vlan(self):
        """Регрессия: раньше VLAN-порт управления не попадал в столбец номера порта управления."""
        C = self.C
        dev = C["PhysicalDevice"](id="d1", serial_number="SN1")
        vlan = C["VLAN"](id="vl1", vlan_id=100, name="Mgmt")
        dev_vlan = C["PhysicalDeviceVLAN"](
            id="dv1", physical_device_id="d1", vlan_id="vl1", is_management=True, ip_address="10.10.10.5", prefix_length=24
        )
        self.table.update({"PhysicalDevice": [dev], "VLAN": [vlan], "PhysicalDeviceVLAN": [dev_vlan]})
        wb = self.build(Path("/tmp/test_reports_5"))
        rows = self.sheet_rows(wb, "Инвентаризац. физ. устройств ИС")
        header = rows[0]
        port_col_idx = header.index("Номер порта управления устройством, если устройство является управляемым")
        self.assertIn("VLAN 100", rows[1][port_col_idx])


class Sheet3Connections(ReportingTestCase):
    """Лист 'Организация подключений'."""

    def _two_devices_two_connections(self):
        C = self.C
        dt_server = C["DeviceType"](id="dt1", name="Сервер")
        dt_switch = C["DeviceType"](id="dt2", name="Коммутатор")
        dev1 = C["PhysicalDevice"](id="d1", device_type_id="dt1", serial_number="123", system_name="srv-204")
        dev2 = C["PhysicalDevice"](id="d2", device_type_id="dt2", serial_number="321", system_name="C2960X_210")
        if1 = C["DeviceInterface"](id="if1", physical_device_id="d1", name="eth0", is_management=False, is_data_transfer=True)
        if2 = C["DeviceInterface"](id="if2", physical_device_id="d2", name="Gi0/1", is_management=False, is_data_transfer=False)
        if3 = C["DeviceInterface"](id="if3", physical_device_id="d1", name="eth1", is_management=True, is_data_transfer=False)
        if4 = C["DeviceInterface"](id="if4", physical_device_id="d2", name="Gi0/2", is_management=True, is_data_transfer=True)
        ct = C["ConnectionType"](id="ct1", name="Ethernet")
        # Намеренно разный порядок src/dst между двумя связями — раньше это приводило
        # к чередованию строк устройств в отчете вместо группировки.
        conn1 = C["Connection"](id="c1", source_interface_id="if1", destination_interface_id="if2", connection_type_id="ct1")
        conn2 = C["Connection"](id="c2", source_interface_id="if4", destination_interface_id="if3", connection_type_id="ct1")
        self.table.update(
            {
                "DeviceType": [dt_server, dt_switch],
                "PhysicalDevice": [dev1, dev2],
                "DeviceInterface": [if1, if2, if3, if4],
                "ConnectionType": [ct],
                "Connection": [conn1, conn2],
            }
        )
        return dev1, dev2

    def test_rows_are_grouped_by_device_not_interleaved(self):
        self._two_devices_two_connections()
        wb = self.build(Path("/tmp/test_reports_6"))
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        serials = [r[2] for r in rows]
        # Все строки одного serial_number должны идти подряд, без чередования.
        seen = []
        for s in serials:
            if not seen or seen[-1] != s:
                seen.append(s)
        self.assertEqual(len(seen), len(set(serials)), f"строки чередуются: {serials}")

    def test_purpose_mapping_from_checkboxes(self):
        self._two_devices_two_connections()
        wb = self.build(Path("/tmp/test_reports_7"))
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        header = self.sheet_rows(wb, "Организация подключений")[0]
        port_idx = header.index("Номер физического или логического порта")
        purpose_idx = header.index(
            "Сведения о назначении линий связи (передача данных или управление активами информационной системы, "
            "средствами защиты информации)"
        )
        by_port = {r[port_idx]: r[purpose_idx] for r in rows}
        self.assertEqual(by_port["eth0"], "Передача данных")
        self.assertEqual(by_port["eth1"], "Управление активами")
        self.assertEqual(by_port["Gi0/2"], "Управление активами, передача данных")
        self.assertEqual(by_port["Gi0/1"], "-")

    def test_disconnected_ports_are_included_and_grouped_by_ip_signature(self):
        C = self.C
        dev1, _ = self._two_devices_two_connections()
        # Два порта без подключения и без IP — должны сгруппироваться в одну строку.
        if5 = C["DeviceInterface"](id="if5", physical_device_id="d1", name="eth2", is_management=False, is_data_transfer=False)
        if6 = C["DeviceInterface"](id="if6", physical_device_id="d1", name="eth3", is_management=False, is_data_transfer=False)
        self.table["DeviceInterface"].extend([if5, if6])
        wb = self.build(Path("/tmp/test_reports_8"))
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        header = self.sheet_rows(wb, "Организация подключений")[0]
        port_idx = header.index("Номер физического или логического порта")
        grouped = [r[port_idx] for r in rows if "eth2" in (r[port_idx] or "") or "eth3" in (r[port_idx] or "")]
        self.assertEqual(len(grouped), 1, "отключенные порты без IP должны объединиться в одну строку")
        self.assertIn("eth2", grouped[0])
        self.assertIn("eth3", grouped[0])

    def test_empty_cells_are_dash_not_blank(self):
        self._two_devices_two_connections()
        wb = self.build(Path("/tmp/test_reports_9"))
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        for row in rows:
            for cell in row:
                self.assertNotEqual(cell, "", "пустая ячейка должна быть заполнена '-'")

    def test_neighbor_ip_uses_management_ips_including_vlan(self):
        """Регрессия: IP соседнего порта должен быть IP управления устройства (включая VLAN), а не
        обязательно IP конкретного физического порта."""
        C = self.C
        dev1, dev2 = self._two_devices_two_connections()
        vlan = C["VLAN"](id="vl1", vlan_id=100, name="Mgmt")
        dev_vlan = C["PhysicalDeviceVLAN"](
            id="dv1", physical_device_id="d1", vlan_id="vl1", is_management=True, ip_address="10.10.10.5", prefix_length=24
        )
        self.table.update({"VLAN": [vlan], "PhysicalDeviceVLAN": [dev_vlan]})
        wb = self.build(Path("/tmp/test_reports_10"))
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        header = self.sheet_rows(wb, "Организация подключений")[0]
        neighbor_ip_idx = header.index("IP-адрес порта соседнего физического устройства ХХХ.ХХХ.ХХХ.ХХХ/24")
        neighbor_serial_idx = header.index("Серийный номер соседнего физического устройства, в том числе ПК пользователей")
        switch_rows = [r for r in rows if r[neighbor_serial_idx] == "123"]  # смотрим со стороны коммутатора на сервер
        self.assertTrue(any("10.10.10.5" in (r[neighbor_ip_idx] or "") for r in switch_rows))

    def test_open_ports_of_interface_are_listed(self):
        """п.1.4 (батч4): открытые порты — свойство КОНКРЕТНОГО интерфейса (owner_type=
        'device_interface', owner_id=id интерфейса), не всего устройства — колонки 'Перечень
        открытых портов...' и 'Протокол (технология)' заполняются только на строке ЭТОГО порта."""
        C = self.C
        dev1, _ = self._two_devices_two_connections()
        # if1 = eth0 устройства d1 (см. _two_devices_two_connections) — порты вешаем именно на него.
        # protocol_catalog_id обязателен (port/protocol больше не колонки OpenPort, см. models.py) —
        # значения резолвятся join'ом к protocol_port_catalogs при построении отчёта.
        cat_ssh = C["ProtocolPortCatalog"](id="cat-ssh", port=22, protocol_type="SSH")
        cat_snmp = C["ProtocolPortCatalog"](id="cat-snmp", port=161, protocol_type="SNMP")
        p1 = C["OpenPort"](id="op1", owner_type="device_interface", owner_id="if1", protocol_catalog_id="cat-ssh", transport_protocol="TCP")
        p2 = C["OpenPort"](
            id="op2", owner_type="device_interface", owner_id="if1", protocol_catalog_id="cat-snmp", transport_protocol="UDP"
        )
        self.table.update({"ProtocolPortCatalog": [cat_ssh, cat_snmp], "OpenPort": [p1, p2]})
        wb = self.build(Path("/tmp/test_reports_11"))
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        header = self.sheet_rows(wb, "Организация подключений")[0]
        port_idx = header.index("Номер физического или логического порта")
        ports_idx = self.col_index(header, "Перечень открытых портов")
        proto_idx = self.col_index(header, "Протокол (технология)")
        eth0_row = next(r for r in rows if r[port_idx] == "eth0")
        eth1_row = next(r for r in rows if r[port_idx] == "eth1")
        self.assertIn("22", eth0_row[ports_idx] or "")
        self.assertIn("161", eth0_row[ports_idx] or "")
        self.assertIn("SSH", eth0_row[proto_idx] or "")
        self.assertIn("SNMP", eth0_row[proto_idx] or "")
        # Регрессия, которую этот фикс устраняет: раньше список открытых портов устройства
        # подставлялся ОДИНАКОВО в каждую строку порта того же устройства — eth1 не должен
        # унаследовать порты, заведённые на eth0.
        self.assertEqual(eth1_row[ports_idx], "-")
        self.assertEqual(eth1_row[proto_idx], "-")

    def test_open_ports_of_legacy_physical_device_owner_are_no_longer_shown(self):
        """Устаревшие записи с owner_type='physical_device' (до фикса п.1.4) не мигрируются
        автоматически для устройств с несколькими интерфейсами (см. докстринг миграции
        1475ab03debc_ports_per_interface) — отчёт больше не читает этот owner_type вовсе, поэтому
        такие записи просто перестают быть видны, а не падают с ошибкой."""
        C = self.C
        self._two_devices_two_connections()
        cat_ssh = C["ProtocolPortCatalog"](id="cat-ssh", port=22, protocol_type="SSH")
        legacy = C["OpenPort"](
            id="op-legacy", owner_type="physical_device", owner_id="d1", protocol_catalog_id="cat-ssh", transport_protocol="TCP"
        )
        self.table.update({"ProtocolPortCatalog": [cat_ssh], "OpenPort": [legacy]})
        wb = self.build(Path("/tmp/test_reports_11b"))
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        header = self.sheet_rows(wb, "Организация подключений")[0]
        ports_idx = self.col_index(header, "Перечень открытых портов")
        self.assertTrue(all((r[ports_idx] or "-") == "-" for r in rows))

    def test_os_name_and_version_joined_by_space_not_semicolon(self):
        """5.2: для 'своего' и соседнего устройства ОС отображается как 'Cisco IOS 15.2',
        а не 'Cisco IOS; 15.2', и в обеих одноимённых колонках сразу."""
        C = self.C
        dev1, dev2 = self._two_devices_two_connections()
        emb1 = C["EmbeddedOperatingSystem"](id="eos1", name="Cisco IOS", version="15.2")
        emb2 = C["EmbeddedOperatingSystem"](id="eos2", name="Huawei VRP", version="8.180")
        dev1.embedded_os_id = "eos1"
        dev2.embedded_os_id = "eos2"
        self.table.update({"EmbeddedOperatingSystem": [emb1, emb2]})
        wb = self.build(Path("/tmp/test_reports_16"))
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        header = self.sheet_rows(wb, "Организация подключений")[0]
        own_os_idx = self.col_index(header, "Наименование и версия операционной системы физического устройства")
        neighbor_os_idx = header.index("Наименование и версия операционной системы соседнего физического устройства")
        own_values = {r[own_os_idx] for r in rows}
        neighbor_values = {r[neighbor_os_idx] for r in rows}
        self.assertIn("Cisco IOS 15.2", own_values)
        self.assertIn("Huawei VRP 8.180", own_values | neighbor_values)
        for value in own_values | neighbor_values:
            self.assertNotIn(";", value or "")

    def test_os_columns_show_both_os_when_both_fields_are_filled(self):
        """Оба столбца «…операционной системы…» листа 3 (своё и соседнее устройство): обе ОС, если заполнены оба поля."""
        C = self.C
        dev1, dev2 = self._two_devices_two_connections()
        dev1.operating_system_id, dev1.embedded_os_id = "os1", "eos1"
        dev2.embedded_os_id = "eos2"
        self.table.update(
            {
                "OperatingSystem": [C["OperatingSystem"](id="os1", name="Windows Server", version="2019")],
                "EmbeddedOperatingSystem": [
                    C["EmbeddedOperatingSystem"](id="eos1", name="HPE iLO 4", version="2.82"),
                    C["EmbeddedOperatingSystem"](id="eos2", name="Cisco IOS", version="15.2"),
                ],
            }
        )
        rows = self.sheet_rows(self.build(Path("/tmp/test_reports_os_both_sheet3")), "Организация подключений")
        header = rows[0]
        own_idx = self.col_index(header, "Наименование и версия операционной системы физического устройства")
        neighbor_idx = header.index("Наименование и версия операционной системы соседнего физического устройства")
        by_serial = {r[2]: (r[own_idx], r[neighbor_idx]) for r in rows[1:]}  # серийный номер владельца строки -> (своя ОС, ОС соседа)
        both = "ОС: Windows Server 2019; Встроенная ОС: HPE iLO 4 2.82"
        self.assertEqual(by_serial["123"], (both, "Cisco IOS 15.2"))
        self.assertEqual(by_serial["321"], ("Cisco IOS 15.2", both))


class Sheet4VirtualMachines(ReportingTestCase):
    """Лист 'Организация управления ВМ'."""

    def test_software_assets_column_is_filled(self):
        """Регрессия: не было справочника/связки 'какое ПО развернуто на ВМ' — колонка
        'Какие программные активы развернуты...' всегда оставалась пустой."""
        C = self.C
        vm = C["VirtualMachine"](id="v1", name="VM-1C")
        sw1 = C["SoftwareAsset"](id="sw1", name="1С:Предприятие")
        sw2 = C["SoftwareAsset"](id="sw2", name="Web-сервер Nginx")
        link1 = C["DeployedSoftware"](id="l1", owner_type="virtual_machine", owner_id="v1", software_asset_id="sw1")
        link2 = C["DeployedSoftware"](id="l2", owner_type="virtual_machine", owner_id="v1", software_asset_id="sw2")
        self.table.update(
            {
                "VirtualMachine": [vm],
                "SoftwareAsset": [sw1, sw2],
                "DeployedSoftware": [link1, link2],
            }
        )
        wb = self.build(Path("/tmp/test_reports_15"))
        rows = self.sheet_rows(wb, "Организация управления ВМ")[1:]
        header = self.sheet_rows(wb, "Организация управления ВМ")[0]
        sw_idx = self.col_index(header, "Какие программные активы развернуты")
        vm_row = next(r for r in rows if r[0] == "VM-1C")
        self.assertIn("1С:Предприятие", vm_row[sw_idx])
        self.assertIn("Web-сервер Nginx", vm_row[sw_idx])

    def test_device_software_appears_in_is_equipment_column(self):
        """Код-ревью (объединение DeviceSoftware/VMSoftware в DeployedSoftware, owner_type/
        owner_id): ветка owner_type='physical_device' раньше не была отдельно проверена этим
        мок-набором тестов (только ВМ-путь выше) — до этого теста перепутанная ветка если/иначе в
        _load_report_data (например, если бы owner_type сравнивался неверно) не была бы поймана."""
        C = self.C
        dev = C["PhysicalDevice"](id="d1", serial_number="SN1", system_name="SRV-1C")
        sw = C["SoftwareAsset"](id="sw1", name="1С:Предприятие")
        link = C["DeployedSoftware"](id="l1", owner_type="physical_device", owner_id="d1", software_asset_id="sw1")
        isys = C["InformationSystem"](id="is1", name="ИС", crypto_protection_enabled=False)
        src = C["InformationSystemSource"](id="src1", information_system_id="is1", source_type="device", owner_id="d1")
        self.table.update(
            {
                "PhysicalDevice": [dev],
                "SoftwareAsset": [sw],
                "DeployedSoftware": [link],
                "InformationSystem": [isys],
                "InformationSystemSource": [src],
            }
        )
        wb = self.build(Path("/tmp/test_reports_16"))
        rows = self.sheet_rows(wb, "Перечень ИС")
        header = rows[0]
        equipment_idx = self.col_index(header, "Оборудование ООО")
        self.assertIn("1С:Предприятие", rows[1][equipment_idx])

    def test_virtualization_env_version_joined_by_space_not_semicolon(self):
        """5.3: 'VMware ESXi 7.0', а не 'VMware ESXi; 7.0'."""
        C = self.C
        hyp_os = C["OperatingSystem"](id="os1", name="VMware ESXi", version="7.0")
        host = C["PhysicalDevice"](id="d1", serial_number="SN1", system_name="esx-01", operating_system_id="os1")
        vm = C["VirtualMachine"](id="v1", name="VM-1", physical_device_id="d1")
        self.table.update({"PhysicalDevice": [host], "OperatingSystem": [hyp_os], "VirtualMachine": [vm]})
        wb = self.build(Path("/tmp/test_reports_17"))
        rows = self.sheet_rows(wb, "Организация управления ВМ")[1:]
        header = self.sheet_rows(wb, "Организация управления ВМ")[0]
        env_idx = self.col_index(header, "Наименование среды виртуализации и ее версия")
        vm_row = next(r for r in rows if r[0] == "VM-1")
        self.assertEqual(vm_row[env_idx], "VMware ESXi 7.0")


class StructuralUnitFiltering(ReportingTestCase):
    """Фильтр по структурной единице(ам) размещения оборудования — задача 'адрес размещения
    физического оборудования дополнительно цепляется к структурной единице' + 'генерация отчётов
    на основании оборудования, входящего в структурную единицу'. Затрагивает все 4 листа
    (см. reporting._allowed_device_ids_for_structural_units/_is_related_device_ids)."""

    def _two_units_two_buildings_two_devices(self):
        C = self.C
        su1 = C["StructuralUnit"](id="su1", name="Филиал А")
        su2 = C["StructuralUnit"](id="su2", name="Филиал Б")
        b1 = C["Building"](id="b1", name="Здание А", structural_unit_id="su1")
        b2 = C["Building"](id="b2", name="Здание Б", structural_unit_id="su2")
        dev1 = C["PhysicalDevice"](id="d1", serial_number="SN-A", system_name="dev-a", building_id="b1")
        dev2 = C["PhysicalDevice"](id="d2", serial_number="SN-B", system_name="dev-b", building_id="b2")
        self.table.update(
            {
                "StructuralUnit": [su1, su2],
                "Building": [b1, b2],
                "PhysicalDevice": [dev1, dev2],
            }
        )
        return dev1, dev2

    def _device_serials(self, wb):
        rows = self.sheet_rows(wb, "Инвентаризац. физ. устройств ИС")[1:]
        header = self.sheet_rows(wb, "Инвентаризац. физ. устройств ИС")[0]
        idx = header.index("Серийный номер устройства")
        return [r[idx] for r in rows]

    def test_no_filter_keeps_all_devices(self):
        """structural_unit_ids не задан (None/пусто) — поведение как раньше, без ограничения."""
        self._two_units_two_buildings_two_devices()
        wb = self.build(Path("/tmp/test_su_nofilter"))
        self.assertCountEqual(self._device_serials(wb), ["SN-A", "SN-B"])

    def test_devices_sheet_limited_to_selected_unit(self):
        self._two_units_two_buildings_two_devices()
        wb = self.build(Path("/tmp/test_su_1"), structural_unit_ids=["su1"])
        self.assertEqual(self._device_serials(wb), ["SN-A"])

    def test_device_without_building_excluded_when_filter_active(self):
        C = self.C
        self._two_units_two_buildings_two_devices()
        dev3 = C["PhysicalDevice"](id="d3", serial_number="SN-NOADDR", system_name="dev-c")
        self.table["PhysicalDevice"].append(dev3)
        wb = self.build(Path("/tmp/test_su_noaddr"), structural_unit_ids=["su1"])
        self.assertEqual(self._device_serials(wb), ["SN-A"])

    def test_multiple_units_selected_at_once(self):
        """'генерация отчётов для нескольких... структурных единиц сразу'."""
        self._two_units_two_buildings_two_devices()
        wb = self.build(Path("/tmp/test_su_multi"), structural_unit_ids=["su1", "su2"])
        self.assertCountEqual(self._device_serials(wb), ["SN-A", "SN-B"])

    def test_parent_unit_selection_includes_child_unit_devices(self):
        """Выбор родительской структурной единицы автоматически захватывает вложенные — не нужно
        отмечать каждую дочернюю единицу по отдельности."""
        C = self.C
        parent = C["StructuralUnit"](id="su-parent", name="Головной офис")
        child = C["StructuralUnit"](id="su-child", name="Филиал (вложенный)", parent_id="su-parent")
        b = C["Building"](id="b1", name="Здание филиала", structural_unit_id="su-child")
        dev = C["PhysicalDevice"](id="d1", serial_number="SN-CHILD", system_name="dev-child", building_id="b1")
        self.table.update({"StructuralUnit": [parent, child], "Building": [b], "PhysicalDevice": [dev]})
        wb = self.build(Path("/tmp/test_su_parent"), structural_unit_ids=["su-parent"])
        self.assertEqual(self._device_serials(wb), ["SN-CHILD"])

    def test_information_system_filtered_by_linked_device(self):
        C = self.C
        dev1, dev2 = self._two_units_two_buildings_two_devices()
        isys = C["InformationSystem"](id="is1", name="ИС на оборудовании филиала А", crypto_protection_enabled=False)
        link = C["InformationSystemSource"](id="src1", information_system_id="is1", source_type="device", owner_id="d1")
        self.table.update({"InformationSystem": [isys], "InformationSystemSource": [link]})
        wb_in = self.build(Path("/tmp/test_su_is_in"), structural_unit_ids=["su1"])
        self.assertEqual([r[1] for r in self.sheet_rows(wb_in, "Перечень ИС")[1:]], ["ИС на оборудовании филиала А"])
        wb_out = self.build(Path("/tmp/test_su_is_out"), structural_unit_ids=["su2"])
        self.assertEqual(self.sheet_rows(wb_out, "Перечень ИС")[1:], [])

    def test_information_system_filtered_by_vm_host_unit(self):
        """ИС, привязанная не напрямую к устройству, а к ВМ — учитывается физический хост ВМ."""
        C = self.C
        dev1, dev2 = self._two_units_two_buildings_two_devices()
        vm = C["VirtualMachine"](id="v1", name="VM-1", physical_device_id="d1", purpose="")
        isys = C["InformationSystem"](id="is1", name="ИС на ВМ филиала А", crypto_protection_enabled=False)
        link = C["InformationSystemSource"](id="src1", information_system_id="is1", source_type="vm", owner_id="v1")
        self.table.update({"VirtualMachine": [vm], "InformationSystem": [isys], "InformationSystemSource": [link]})
        wb_in = self.build(Path("/tmp/test_su_isvm_in"), structural_unit_ids=["su1"])
        self.assertEqual([r[1] for r in self.sheet_rows(wb_in, "Перечень ИС")[1:]], ["ИС на ВМ филиала А"])
        wb_out = self.build(Path("/tmp/test_su_isvm_out"), structural_unit_ids=["su2"])
        self.assertEqual(self.sheet_rows(wb_out, "Перечень ИС")[1:], [])

    def test_information_system_without_equipment_excluded_when_filter_active(self):
        C = self.C
        self._two_units_two_buildings_two_devices()
        isys = C["InformationSystem"](id="is1", name="ИС без оборудования", crypto_protection_enabled=False)
        self.table.update({"InformationSystem": [isys]})
        wb = self.build(Path("/tmp/test_su_is_noequip"), structural_unit_ids=["su1"])
        self.assertEqual(self.sheet_rows(wb, "Перечень ИС")[1:], [])

    def test_vm_sheet_filtered_by_host_unit(self):
        C = self.C
        dev1, dev2 = self._two_units_two_buildings_two_devices()
        vm1 = C["VirtualMachine"](id="v1", name="VM-A", physical_device_id="d1", purpose="")
        vm2 = C["VirtualMachine"](id="v2", name="VM-B", physical_device_id="d2", purpose="")
        vm3 = C["VirtualMachine"](id="v3", name="VM-без-хоста", purpose="")
        self.table.update({"VirtualMachine": [vm1, vm2, vm3]})
        wb = self.build(Path("/tmp/test_su_vm"), structural_unit_ids=["su1"])
        rows = self.sheet_rows(wb, "Организация управления ВМ")[1:]
        self.assertEqual([r[0] for r in rows], ["VM-A"])

    def test_connections_sheet_shows_own_side_even_if_neighbor_outside_unit(self):
        """Соединение между устройством из выбранной единицы и устройством вне неё: строка "от лица"
        устройства ВНУТРИ единицы должна остаться (сосед — как контекст), а строка "от лица" соседа
        снаружи — нет."""
        C = self.C
        dev1, dev2 = self._two_units_two_buildings_two_devices()
        if1 = C["DeviceInterface"](id="if1", physical_device_id="d1", name="eth0", is_management=False, is_data_transfer=True)
        if2 = C["DeviceInterface"](id="if2", physical_device_id="d2", name="eth0", is_management=False, is_data_transfer=True)
        ct = C["ConnectionType"](id="ct1", name="Ethernet")
        conn = C["Connection"](id="c1", source_interface_id="if1", destination_interface_id="if2", connection_type_id="ct1")
        self.table.update({"DeviceInterface": [if1, if2], "ConnectionType": [ct], "Connection": [conn]})
        wb = self.build(Path("/tmp/test_su_conn"), structural_unit_ids=["su1"])
        rows = self.sheet_rows(wb, "Организация подключений")[1:]
        header = self.sheet_rows(wb, "Организация подключений")[0]
        serial_idx = header.index("Серийный номер устройства")
        neighbor_serial_idx = header.index("Серийный номер соседнего физического устройства, в том числе ПК пользователей")
        self.assertEqual([r[serial_idx] for r in rows], ["SN-A"])
        self.assertEqual(rows[0][neighbor_serial_idx], "SN-B")


if __name__ == "__main__":
    unittest.main()
