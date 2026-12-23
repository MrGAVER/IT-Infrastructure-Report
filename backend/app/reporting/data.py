"""Загрузка данных реестра для отчёта: ReportData и шаги, которые его наполняют.

Единственное место, где отчёт читает БД. Раньше шаги дописывали около шестидесяти атрибутов в общий `SimpleNamespace`: опечатка в имени
или перестановка шагов проявлялись только при сборке отчёта, а состав контейнера держался лишь на тесте. Теперь каждый шаг возвращает
свой кусок полей (словарь), а `ReportData(**…)` собирает их в типизированный неизменяемый объект: пропущенное или лишнее поле — сразу
`TypeError` с именем поля, а состав описан ниже явно и закреплён tests/test_report_data_behaviour.py.

Состав и содержимое ReportData — контракт для листов Excel, конструктора отчётов (services/report_registry_rows.py) и структурного
приложения (services/structural_appendix.py).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass, replace
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..constants import OwnerType
from ..models import (
    Building,
    Connection,
    ConnectionType,
    Container,
    CryptoProtectionMeans,
    Department,
    DeployedSoftware,
    DeviceInterface,
    DeviceModel,
    DeviceSubinterface,
    DeviceType,
    EmbeddedOperatingSystem,
    InformationSystem,
    InformationSystemSource,
    InterfaceType,
    InterfaceVLAN,
    IPAddress,
    ISDepartment,
    ISPlacementAsset,
    ISProtocol,
    Manufacturer,
    OpenPort,
    OperatingSystem,
    PhysicalDevice,
    PhysicalDeviceVLAN,
    PlacementAsset,
    ProtocolPortCatalog,
    Room,
    SoftwareAsset,
    StructuralUnit,
    SupportMethod,
    SupportOrganization,
    VirtualMachine,
    VLAN,
)
from ..services.port_vlans import carries_all_vlans, effective_vlan_ids


@dataclass(frozen=True, slots=True)
class ReportData:
    """Весь реестр, нужный для четырёх листов отчёта, одним объектом.

    Три вида полей: списки записей (`devices`, `vms`, …), словари «id → запись» (`device_map`, …) и словари «ключ → список записей»
    (`ips_by_iface`, …). Словари списков — `defaultdict(list)`: листы читают их через [] и не должны падать на отсутствующем ключе.

    Фильтр по структурным единицам сужает только перечисления `devices`, `vms` и `systems` (и задаёт `allowed_device_ids`); словари
    `device_map`, `vm_map`, `container_map` и связи ИС остаются ПОЛНЫМИ — они нужны для поиска соседних устройств и хостов независимо
    от фильтра. Объект неизменяемый: фильтр возвращает копию (`dataclasses.replace`)."""

    # --- организация (load_organization) ---
    systems: list[InformationSystem]
    departments: list[Department]
    dep_map: dict[str, Department]
    support_orgs: list[SupportOrganization]
    support_map: dict[str, SupportOrganization]
    # --- устройства и справочники (_load_device_catalogs) ---
    devices: list[PhysicalDevice]
    device_map: dict[str, PhysicalDevice]
    device_types: dict[str, DeviceType]
    manufacturers: dict[str, Manufacturer]
    models: dict[str, DeviceModel]
    buildings: dict[str, Building]
    rooms: dict[str, Room]
    structural_units: dict[str, StructuralUnit]
    operating_systems: dict[str, OperatingSystem]
    embedded_os: dict[str, EmbeddedOperatingSystem]
    support_methods: dict[str, SupportMethod]
    crypto_means: dict[str, CryptoProtectionMeans]
    placement_assets: dict[str, PlacementAsset]
    placement_by_is: defaultdict[str, list[ISPlacementAsset]]
    interface_types: dict[str, InterfaceType]
    # --- порты, подинтерфейсы и IP-адреса (_load_interfaces_and_addresses) ---
    interfaces: list[DeviceInterface]
    iface_map: dict[str, DeviceInterface]
    interface_ips: list[IPAddress]
    ips_by_iface: defaultdict[str, list[IPAddress]]
    ifaces_by_device: defaultdict[str, list[DeviceInterface]]
    subinterfaces: list[DeviceSubinterface]
    ips_by_sub: defaultdict[str, list[IPAddress]]
    vmips: list[IPAddress]
    vmips_by_vm: defaultdict[str, list[IPAddress]]
    source_ips: list[IPAddress]
    ips_by_source: defaultdict[str, list[IPAddress]]
    # --- ВМ, контейнеры, протоколы, связи, подключения, открытые порты (_load_virtualization_and_links) ---
    vms: list[VirtualMachine]
    vm_map: dict[str, VirtualMachine]
    containers: list[Container]
    container_map: dict[str, Container]
    protocols: list[ProtocolPortCatalog]
    protocol_catalog: dict[str, ProtocolPortCatalog]
    is_deps: list[ISDepartment]
    is_protocols: list[ISProtocol]
    is_sources: list[InformationSystemSource]
    conns: list[Connection]
    connection_types: dict[str, ConnectionType]
    open_ports: list[OpenPort]
    open_ports_by_owner: defaultdict[tuple[str, str], list[OpenPort]]
    # --- VLAN (_load_vlans) ---
    vlans: list[VLAN]
    vlan_map: dict[str, VLAN]
    iface_vlans: list[InterfaceVLAN]
    vlan_by_iface: defaultdict[str, list[VLAN | None]]
    device_vlan_rows: list[PhysicalDeviceVLAN]
    device_vlan_by_device: defaultdict[str, list[PhysicalDeviceVLAN]]
    # --- подинтерфейсы по портам и устройствам (_arrange_subinterfaces) ---
    subs_by_iface: defaultdict[str, list[DeviceSubinterface]]
    subs_by_device: defaultdict[str, list[DeviceSubinterface]]
    # --- ПО (_load_software) ---
    deployed_software: list[DeployedSoftware]
    software: dict[str, SoftwareAsset]
    software_by_vm: defaultdict[str, list[SoftwareAsset]]
    software_by_device: defaultdict[str, list[SoftwareAsset]]
    # --- связи ИС (_group_information_system_links) ---
    dep_by_is: defaultdict[str, list[ISDepartment]]
    protocol_by_is: defaultdict[str, list[ISProtocol]]
    source_by_is: defaultdict[str, list[InformationSystemSource]]
    # --- фильтр по структурным единицам: None — фильтр не активен ---
    allowed_device_ids: Optional[set[str]] = None


def expand_structural_unit_ids(structural_units: dict, selected_ids: list) -> set:
    """Расширяет выбранные ID структурных единиц их потомками (по parent_id, тот же паттерн
    иерархии, что и у Department) — выбор родительской единицы автоматически захватывает все
    вложенные, без необходимости отмечать каждую по отдельности в UI."""
    children_by_parent = defaultdict(list)
    for u in structural_units.values():
        if u.parent_id:
            children_by_parent[u.parent_id].append(u.id)
    selected = {x for x in selected_ids if x in structural_units}
    stack = list(selected)
    while stack:
        uid = stack.pop()
        for child_id in children_by_parent.get(uid, []):
            if child_id not in selected:
                selected.add(child_id)
                stack.append(child_id)
    return selected


def _allowed_device_ids_for_structural_units(d: ReportData, structural_unit_ids: Optional[list]) -> Optional[set]:
    """None — фильтр не активен, разрешены все устройства (текущее поведение без выбора структурных
    единиц). Иначе — набор id физических устройств, чьё здание размещения (PhysicalDevice.building_id
    -> Building.structural_unit_id) относится к одной из выбранных структурных единиц или их
    потомков. Работает целиком на уже загруженных в d данных (без доп. запросов к БД) — d.devices
    в момент вызова ещё полный (фильтрация списков применяется ПОСЛЕ, см. конец load_report_data),
    d.buildings/d.structural_units загружены полностью."""
    if not structural_unit_ids:
        return None
    expanded = expand_structural_unit_ids(d.structural_units, structural_unit_ids)
    allowed_building_ids = {b.id for b in d.buildings.values() if b.structural_unit_id in expanded}
    return {dev.id for dev in d.devices if dev.building_id in allowed_building_ids}


def is_source_links(obj: InformationSystem, d: ReportData) -> tuple[list[PhysicalDevice], list[VirtualMachine], list[Container]]:
    """Возвращает (linked_devices, linked_vms, linked_containers) для одной ИС из унифицированных
    source-записей (InformationSystemSource — единственный механизм этой связи с миграции
    b7f2c1e5a904, см. models/). Вынесено из is_row_values(), чтобы эту же логику мог
    переиспользовать _is_related_device_ids() (фильтр листа 'Перечень ИС' по структурной единице)
    без дублирования и риска разойтись."""
    linked_devices: list[PhysicalDevice] = []
    linked_vms: list[VirtualMachine] = []
    linked_containers: list[Container] = []
    for src in d.source_by_is[obj.id]:
        # owner_id хранит id устройства/ВМ/контейнера в зависимости от source_type (миграция
        # 944bd490d967, см. models.InformationSystemSource) — раньше это были три отдельные колонки.
        if src.source_type == "device" and src.owner_id in d.device_map:
            dev = d.device_map[src.owner_id]
            if dev not in linked_devices:
                linked_devices.append(dev)
        elif src.source_type == "vm" and src.owner_id in d.vm_map:
            v = d.vm_map[src.owner_id]
            if v not in linked_vms:
                linked_vms.append(v)
        elif src.source_type == "container" and src.owner_id in d.container_map:
            c = d.container_map[src.owner_id]
            if c not in linked_containers:
                linked_containers.append(c)
    return linked_devices, linked_vms, linked_containers


def _is_related_device_ids(obj: InformationSystem, d: ReportData) -> set[str]:
    """Physical device ids, связанные с ИС напрямую или как хост её ВМ/контейнера — используется
    для фильтрации листа 'Перечень ИС' по структурной единице: ИС попадает в отчёт, только если
    хотя бы один из этих id входит в allowed_device_ids (см. _allowed_device_ids_for_structural_units)."""
    linked_devices, linked_vms, linked_containers = is_source_links(obj, d)
    ids = {dev.id for dev in linked_devices}
    for v in linked_vms:
        if v.physical_device_id:
            ids.add(v.physical_device_id)
    for c in linked_containers:
        if c.physical_device_id:
            ids.add(c.physical_device_id)
        elif c.virtual_machine_id and c.virtual_machine_id in d.vm_map:
            host_vm = d.vm_map[c.virtual_machine_id]
            if host_vm.physical_device_id:
                ids.add(host_vm.physical_device_id)
    return ids


def _by_id(rows: Iterable[Any]) -> dict[str, Any]:
    return {x.id: x for x in rows}


def _group_by(rows: Iterable[Any], key: Callable[[Any], Hashable]) -> defaultdict[Any, list[Any]]:
    """defaultdict(list): листы читают его через [] и не должны падать на отсутствующем ключе."""
    grouped: defaultdict[Any, list[Any]] = defaultdict(list)
    for row in rows:
        grouped[key(row)].append(row)
    return grouped


def _load_organization(session: Session, only_is: Optional[str]) -> dict[str, Any]:
    """Информационные системы (все или одна), подразделения и организации поддержки."""
    systems = select(InformationSystem).where(InformationSystem.id == only_is) if only_is else select(InformationSystem)
    systems_rows = session.scalars(systems.order_by(InformationSystem.name)).all()
    departments = session.scalars(select(Department)).all()
    support_orgs = session.scalars(select(SupportOrganization)).all()
    return {
        "systems": systems_rows,
        "departments": departments,
        "dep_map": _by_id(departments),
        "support_orgs": support_orgs,
        "support_map": _by_id(support_orgs),
    }


def _load_device_catalogs(session: Session) -> dict[str, Any]:
    """Устройства и справочники, на которые они ссылаются (тип, производитель, модель, место, ОС), а также
    справочники ИС (способ поддержки, СКЗИ, размещение) и типы интерфейсов."""
    # Устройства без системного имени — первыми: NULL в SQLite сортируется первым, в PostgreSQL последним, а порядок листов
    # должен быть одинаковым на обоих (отсюда явное «IS NULL DESC», а не полагание на умолчание СУБД).
    devices = session.scalars(
        select(PhysicalDevice).order_by(
            PhysicalDevice.system_name.is_(None).desc(), PhysicalDevice.system_name, PhysicalDevice.serial_number
        )
    ).all()
    return {
        "devices": devices,
        "device_map": _by_id(devices),
        "device_types": _by_id(session.scalars(select(DeviceType)).all()),
        "manufacturers": _by_id(session.scalars(select(Manufacturer)).all()),
        "models": _by_id(session.scalars(select(DeviceModel)).all()),
        "buildings": _by_id(session.scalars(select(Building)).all()),
        "rooms": _by_id(session.scalars(select(Room)).all()),
        "structural_units": _by_id(session.scalars(select(StructuralUnit)).all()),
        "operating_systems": _by_id(session.scalars(select(OperatingSystem)).all()),
        "embedded_os": _by_id(session.scalars(select(EmbeddedOperatingSystem)).all()),
        "support_methods": _by_id(session.scalars(select(SupportMethod)).all()),
        "crypto_means": _by_id(session.scalars(select(CryptoProtectionMeans)).all()),
        "placement_assets": _by_id(session.scalars(select(PlacementAsset)).all()),
        "placement_by_is": _group_by(session.scalars(select(ISPlacementAsset)).all(), lambda x: x.information_system_id),
        "interface_types": _by_id(session.scalars(select(InterfaceType)).all()),
    }


def _load_interfaces_and_addresses(session: Session) -> dict[str, Any]:
    """Порты, подинтерфейсы и IP-адреса по видам владельца (порт, подинтерфейс, ВМ, источник ИС); адреса других
    владельцев (например, «physical_device») в отчёт не попадают. Раскладка подинтерфейсов по портам и устройствам —
    в _arrange_subinterfaces, когда загружен справочник VLAN."""
    interfaces = session.scalars(select(DeviceInterface).order_by(DeviceInterface.name)).all()
    interface_ips = session.scalars(
        select(IPAddress).where(IPAddress.owner_type == OwnerType.DEVICE_INTERFACE).order_by(IPAddress.ip_address)
    ).all()
    # Подинтерфейсы портов (models.DeviceSubinterface) и их IP (owner_type='device_subinterface'); открытые порты
    # подинтерфейсов лежат в общем open_ports_by_owner под ключом ('device_subinterface', id).
    subinterfaces = session.scalars(select(DeviceSubinterface).order_by(DeviceSubinterface.name)).all()
    ips_by_sub = _group_by(
        session.scalars(
            select(IPAddress).where(IPAddress.owner_type == OwnerType.DEVICE_SUBINTERFACE).order_by(IPAddress.ip_address)
        ).all(),
        lambda x: x.owner_id,
    )
    vmips = session.scalars(select(IPAddress).where(IPAddress.owner_type == OwnerType.VIRTUAL_MACHINE).order_by(IPAddress.ip_address)).all()
    source_ips = session.scalars(select(IPAddress).where(IPAddress.owner_type == OwnerType.INFORMATION_SYSTEM_SOURCE)).all()
    return {
        "interfaces": interfaces,
        "iface_map": _by_id(interfaces),
        "interface_ips": interface_ips,
        "ips_by_iface": _group_by(interface_ips, lambda x: x.owner_id),
        "ifaces_by_device": _group_by(interfaces, lambda x: x.physical_device_id),
        "subinterfaces": subinterfaces,
        "ips_by_sub": ips_by_sub,
        "vmips": vmips,
        "vmips_by_vm": _group_by(vmips, lambda x: x.owner_id),
        "source_ips": source_ips,
        "ips_by_source": _group_by(source_ips, lambda x: x.owner_id),
    }


def _load_virtualization_and_links(session: Session) -> dict[str, Any]:
    """ВМ, контейнеры, справочник протоколов, связи ИС (подразделения, протоколы, источники), подключения и открытые порты."""
    vms = session.scalars(select(VirtualMachine).order_by(VirtualMachine.name)).all()
    containers = session.scalars(select(Container)).all()
    protocols = session.scalars(select(ProtocolPortCatalog)).all()
    open_ports = session.scalars(select(OpenPort)).all()
    return {
        "vms": vms,
        "vm_map": _by_id(vms),
        "containers": containers,
        "container_map": _by_id(containers),
        "protocols": protocols,
        "protocol_catalog": _by_id(protocols),
        "is_deps": session.scalars(select(ISDepartment)).all(),
        "is_protocols": session.scalars(select(ISProtocol)).all(),
        "is_sources": session.scalars(select(InformationSystemSource)).all(),
        "conns": session.scalars(select(Connection).order_by(Connection.created_at)).all(),
        "connection_types": _by_id(session.scalars(select(ConnectionType)).all()),
        "open_ports": open_ports,
        "open_ports_by_owner": _group_by(open_ports, lambda x: (x.owner_type, x.owner_id)),
    }


def _load_vlans(session: Session, interfaces: list[DeviceInterface]) -> dict[str, Any]:
    """Справочник VLAN, VLAN устройств и VLAN портов (interfaces — порты, уже загруженные предыдущим шагом)."""
    vlans = session.scalars(select(VLAN)).all()
    vlan_map = _by_id(vlans)
    iface_vlans = session.scalars(select(InterfaceVLAN)).all()
    vlan_by_iface: defaultdict[str, list[VLAN | None]] = defaultdict(list)
    device_vlan_rows = session.scalars(select(PhysicalDeviceVLAN)).all()
    # Порт с «Все VLAN» хранит только признак: его VLAN — все VLAN устройства (тип ∪ собственные), по номеру
    # (services/port_vlans.py). Связи такого порта (их быть не должно) игнорируются, у остальных — выбранные.
    all_vlans_ports = [x for x in interfaces if carries_all_vlans(x)]
    all_vlans_ids = {x.id for x in all_vlans_ports}
    for iface_vlan in iface_vlans:
        if iface_vlan.interface_id not in all_vlans_ids:
            vlan_by_iface[iface_vlan.interface_id].append(vlan_map.get(iface_vlan.vlan_id))
    if all_vlans_ports:
        derived = effective_vlan_ids(session, [x.id for x in all_vlans_ports])
        for port in all_vlans_ports:
            numbered = sorted((v for v in derived.get(port.id, ()) if v in vlan_map), key=lambda v: (vlan_map[v].vlan_id, v))
            vlan_by_iface[port.id] = [vlan_map[v] for v in numbered]
    return {
        "vlans": vlans,
        "vlan_map": vlan_map,
        "iface_vlans": iface_vlans,
        "vlan_by_iface": vlan_by_iface,
        "device_vlan_rows": device_vlan_rows,
        "device_vlan_by_device": _group_by(device_vlan_rows, lambda x: x.physical_device_id),
    }


def _arrange_subinterfaces(
    subinterfaces: list[DeviceSubinterface], interfaces: list[DeviceInterface], vlan_map: dict[str, VLAN]
) -> dict[str, Any]:
    """Подинтерфейсы по портам (порядок: по номеру VLAN, затем по имени) и по устройствам (в порядке портов)."""

    def order(sub: DeviceSubinterface) -> tuple[int, str]:
        vlan = vlan_map.get(sub.vlan_id)
        return (vlan.vlan_id if vlan else 0, (sub.name or "").casefold())

    subs_by_iface = _group_by(sorted(subinterfaces, key=order), lambda x: x.parent_interface_id)
    subs_by_device: defaultdict[str, list[DeviceSubinterface]] = defaultdict(list)
    for iface in interfaces:
        subs_by_device[iface.physical_device_id] += subs_by_iface.get(iface.id, [])
    return {"subs_by_iface": subs_by_iface, "subs_by_device": subs_by_device}


def _load_software(session: Session) -> dict[str, Any]:
    """ПО: на ВМ — в software_by_vm, на всём остальном (устройство, контейнер) — в software_by_device."""
    deployed_software = session.scalars(select(DeployedSoftware)).all()
    software = _by_id(session.scalars(select(SoftwareAsset)).all())
    software_by_vm: defaultdict[str, list[SoftwareAsset]] = defaultdict(list)
    software_by_device: defaultdict[str, list[SoftwareAsset]] = defaultdict(list)
    for link in deployed_software:
        if link.software_asset_id not in software:
            continue
        target = software_by_vm if link.owner_type == "virtual_machine" else software_by_device
        target[link.owner_id].append(software[link.software_asset_id])
    return {
        "deployed_software": deployed_software,
        "software": software,
        "software_by_vm": software_by_vm,
        "software_by_device": software_by_device,
    }


def _group_information_system_links(
    is_deps: list[ISDepartment], is_protocols: list[ISProtocol], is_sources: list[InformationSystemSource]
) -> dict[str, Any]:
    return {
        "dep_by_is": _group_by(is_deps, lambda x: x.information_system_id),
        "protocol_by_is": _group_by(is_protocols, lambda x: x.information_system_id),
        "source_by_is": _group_by(is_sources, lambda x: x.information_system_id),
    }


def _apply_structural_unit_filter(d: ReportData, structural_unit_ids: Optional[list]) -> ReportData:
    """Фильтр по структурным единицам применяется В КОНЦЕ, когда все lookup-словари (device_map/
    vm_map/container_map/source_by_is/...) уже полностью загружены: _is_related_device_ids() и
    поиск соседних устройств на листе 3 должны видеть ПОЛНЫЙ реестр независимо от фильтра, сужаются
    только сами списки-перечисления (devices/vms/systems) и флаг allowed_device_ids. Возвращает копию: ReportData неизменяема."""
    allowed = _allowed_device_ids_for_structural_units(d, structural_unit_ids)
    if allowed is None:
        return d
    return replace(
        d,
        allowed_device_ids=allowed,
        devices=[x for x in d.devices if x.id in allowed],
        vms=[x for x in d.vms if x.physical_device_id in allowed],
        systems=[x for x in d.systems if _is_related_device_ids(x, d) & allowed],
    )


def load_report_data(session: Session, only_is: Optional[str], structural_unit_ids: Optional[list] = None) -> ReportData:
    """Загружает пачками весь реестр, нужный для четырёх листов. Это одна точка входа, а не по одной на лист: многие справочники
    общие для листов (device_map, ifaces_by_device, embedded_os и др.), и однократная загрузка не плодит лишние запросы. Внутри —
    шаги, каждый возвращает свой кусок полей (порядок важен: VLAN нужны загруженные порты, раскладка подинтерфейсов опирается на
    справочник VLAN, фильтр — на всё загруженное).

    structural_unit_ids — необязательный фильтр по структурным единицам (см.
    _allowed_device_ids_for_structural_units): если задан, devices/vms/systems в конце функции
    сужаются до записей, относящихся к выбранным единицам, а allowed_device_ids хранит набор
    допустимых id устройств (или None, если фильтр не активен) для листа 'Организация подключений'
    (см. connection_row_values_list). device_map/vm_map/container_map остаются ПОЛНЫМИ
    (не сужаются) — они нужны для корректного поиска соседних устройств/хостов независимо от фильтра.

    Состав и содержимое результата — контракт для листов Excel, конструктора отчётов и структурного приложения;
    закреплён tests/test_report_data_behaviour.py."""
    organization = _load_organization(session, only_is)
    catalogs = _load_device_catalogs(session)
    addresses = _load_interfaces_and_addresses(session)
    virtualization = _load_virtualization_and_links(session)
    vlans = _load_vlans(session, addresses["interfaces"])
    subinterfaces = _arrange_subinterfaces(addresses["subinterfaces"], addresses["interfaces"], vlans["vlan_map"])
    software = _load_software(session)
    links = _group_information_system_links(virtualization["is_deps"], virtualization["is_protocols"], virtualization["is_sources"])
    data = ReportData(**organization, **catalogs, **addresses, **virtualization, **vlans, **subinterfaces, **software, **links)
    return _apply_structural_unit_filter(data, structural_unit_ids)
