"""
Данные для Word-документа «Приложение к структурной схеме» (ЕАИС) — три таблицы по образцу
регламентированного документа заказчика:

1. «Сведения о назначении линий связи» — по строке на каждое действующее подключение
   (устройство (порт) — устройство (порт)); назначение линии — общее для группы подряд идущих строк.
2. «Перечень виртуальных локальных вычислительных сетей (VLAN)» — VLAN, сгруппированные под
   строкой-заголовком устройства; устройства одного стека — одна группа с перечнем серийных номеров.
3. «Перечень телекоммуникационного оборудования» — все физические устройства реестра, место
   размещения у подряд идущих устройств в одном помещении общее.

Модуль только собирает данные (без python-docx): отрисовка — structural_appendix_docx.py. Разделение
нужно, чтобы правила отбора и подписей проверялись тестами без разбора docx-файла.

Источник данных — тот же загрузчик реестра, что у регламентированного Excel-отчёта
(reporting.load_report_data), поэтому фильтр по структурным единицам и состав устройств не могут
разойтись с ним: при активном фильтре в документ попадают устройства выбранных единиц, а подключение
— если хотя бы один его конец принадлежит этим устройствам (второй конец остаётся контекстом линии).

Правила, не очевидные из образца:

- Назначение линии — объединение ролей обоих портов (и их подинтерфейсов): «управление активами»
  (is_management), «передача данных» (is_data_transfer) либо обе роли. Порядок групп в таблице 1 —
  управление, передача данных, оба назначения, без назначения; внутри группы — порядок создания
  подключений. Неактивные подключения (is_active = false) в документ не попадают.
- Необязательный режим include_reverse_links («с обратными подключениями») — как в Excel-отчёте, где
  каждая сторона связи получает строку от «своего» порта: после строки подключения идёт обратная
  (второй конец — слева, первый — справа). В этом режиме назначение КАЖДОЙ строки (и прямой, и
  обратной) берётся из полей её собственного (левого) порта и его подинтерфейсов, как столбец
  «Сведения о назначении линий связи» листа «Организация подключений»; если у собственного порта
  ролей нет, берутся роли противоположного конца — это та же физическая линия, а роль в реестре
  нередко отмечена только с одной стороны (например, у iLO сервера, но не у порта коммутатора), и
  без этого обратные строки остались бы без назначения. Без режима назначение прежнее — объединение
  ролей обоих концов. Фильтр по структурным единицам действует на пару целиком: обе строки есть,
  если хотя бы один конец принадлежит выбранным устройствам. Группы и порядок — те же, строки встают
  в свою группу назначения в порядке создания подключений (обратная — сразу после прямой, если
  назначение совпало). Неактивные подключения обратной строки не имеют.
- Наименование оборудования — «производитель модель» (производитель не дублируется, если модель
  уже начинается с него); у устройства без модели — тип устройства, без типа — серийный номер.
  В заголовке группы VLAN перед наименованием стоит тип устройства («Коммутатор Cisco WS-C3750X-48»).
- В таблице VLAN показывается только то, что заведено на устройстве (PhysicalDeviceVLAN): адресация
  — «IP/префикс» как введено; устройства без VLAN в таблицу не попадают. У стека VLAN объединяются по
  участникам без дублей (при общей настройке стека у всех участников одинаковые копии).
- IP-адреса управления показываются без префикса, по одному на строку ячейки (как у СХД с
  несколькими контроллерами в образце).
- Порядок устройств — порядок создания в реестре; участники одного стека идут подряд.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DeviceStackMember
from ..reporting import ReportData, load_report_data
from .computed import device_management_ports_and_ips
from .device_label import clean_system_name, device_label

PURPOSE_MANAGEMENT = "управление активами"
PURPOSE_DATA = "передача данных"
PURPOSE_BOTH = "передача данных и управление активами"

# Порядок групп таблицы 1: (набор ролей, подпись). Группа без ролей — последняя, подпись пустая.
_PURPOSE_GROUPS: tuple[tuple[frozenset[str], str], ...] = (
    (frozenset({"management"}), PURPOSE_MANAGEMENT),
    (frozenset({"data"}), PURPOSE_DATA),
    (frozenset({"management", "data"}), PURPOSE_BOTH),
    (frozenset(), ""),
)


@dataclass(frozen=True)
class LinkRow:
    left: str
    right: str
    purpose: str


@dataclass(frozen=True)
class VlanRow:
    vlan_id: str
    name: str
    addressing: str


@dataclass(frozen=True)
class VlanGroup:
    title: str
    rows: list[VlanRow]


@dataclass(frozen=True)
class EquipmentRow:
    name: str
    serial_number: str
    system_name: str
    management_ips: list[str]
    placement: str
    # Ключ слияния ячейки «Место размещения»: одинаковые подписи в разных зданиях не склеиваются.
    placement_key: tuple[Optional[str], Optional[str]]


@dataclass(frozen=True)
class AppendixData:
    links: list[LinkRow] = field(default_factory=list)
    vlan_groups: list[VlanGroup] = field(default_factory=list)
    equipment: list[EquipmentRow] = field(default_factory=list)


def _naive(moment: Optional[datetime]) -> datetime:
    """Момент создания без часового пояса — значения из разных СУБД/сессий иначе нельзя сравнивать."""
    return moment.replace(tzinfo=None) if moment else datetime.min


def _natural(text: str) -> tuple[Any, ...]:
    """Ключ «естественной» сортировки строки: Gi1/0/2 раньше Gi1/0/10."""
    parts: list[Any] = []
    digits = ""
    for char in text.casefold():
        if char.isdigit():
            digits += char
            continue
        if digits:
            parts.append((0, int(digits)))
            digits = ""
        parts.append((1, char))
    if digits:
        parts.append((0, int(digits)))
    return tuple(parts)


def equipment_name(dev: Any, d: ReportData) -> str:
    """«Производитель модель»; без модели — тип устройства, без типа — серийный номер."""
    model = d.models.get(dev.model_id)
    # Производитель устройства необязателен, а у модели обязателен — без своего берём производителя модели.
    manufacturer = d.manufacturers.get(dev.manufacturer_id) or (d.manufacturers.get(model.manufacturer_id) if model else None)
    maker = (manufacturer.name if manufacturer else "").strip()
    model_name = (model.model if model else "").strip()
    if maker and model_name and not model_name.casefold().startswith(maker.casefold()):
        return f"{maker} {model_name}"
    if model_name or maker:
        return model_name or maker
    device_type = d.device_types.get(dev.device_type_id)
    return (device_type.name if device_type else "").strip() or dev.serial_number


def _device_label(dev: Any) -> str:
    return device_label(dev)


def _port_roles(iface: Any, d: ReportData) -> set[str]:
    """Роли порта и его подинтерфейсов: управление может висеть на подинтерфейсе (Gi0/0.99), но линия
    связи при этом физически одна — порт."""
    roles: set[str] = set()
    for item in [iface, *d.subs_by_iface.get(iface.id, [])]:
        if item.is_management:
            roles.add("management")
        if item.is_data_transfer:
            roles.add("data")
    return roles


def _purpose_rank(roles: set[str]) -> int:
    for rank, (group_roles, _label) in enumerate(_PURPOSE_GROUPS):
        if group_roles == roles:
            return rank
    return len(_PURPOSE_GROUPS) - 1


def _link_end(dev: Any, iface: Any, d: ReportData) -> str:
    """Конец линии связи: «Производитель модель (системное имя) (порт)»."""
    return f"{equipment_name(dev, d)} ({_device_label(dev)}) ({iface.name})"


def _link_rows(d: ReportData, include_reverse: bool = False) -> list[LinkRow]:
    """Строки таблицы 1. include_reverse=True добавляет к каждой линии обратную строку (см. докстринг модуля)."""
    allowed = d.allowed_device_ids
    ranked: list[tuple[int, LinkRow]] = []
    for conn in d.conns:  # уже в порядке создания
        if conn.is_active is False:
            continue
        src = d.iface_map.get(conn.source_interface_id)
        dst = d.iface_map.get(conn.destination_interface_id)
        if not src or not dst:
            continue
        src_dev = d.device_map.get(src.physical_device_id)
        dst_dev = d.device_map.get(dst.physical_device_id)
        if not src_dev or not dst_dev:
            continue
        if allowed is not None and src_dev.id not in allowed and dst_dev.id not in allowed:
            continue
        src_end = _link_end(src_dev, src, d)
        dst_end = _link_end(dst_dev, dst, d)
        src_roles = _port_roles(src, d)
        dst_roles = _port_roles(dst, d)
        if include_reverse:
            # Как в Excel: назначение строки — из полей её собственного порта; нет своих ролей — роли второго конца линии.
            forward_roles, reverse_roles = src_roles or dst_roles, dst_roles or src_roles
        else:
            forward_roles, reverse_roles = src_roles | dst_roles, set()
        rank = _purpose_rank(forward_roles)
        ranked.append((rank, LinkRow(left=src_end, right=dst_end, purpose=_PURPOSE_GROUPS[rank][1])))
        if include_reverse:
            reverse_rank = _purpose_rank(reverse_roles)
            ranked.append((reverse_rank, LinkRow(left=dst_end, right=src_end, purpose=_PURPOSE_GROUPS[reverse_rank][1])))
    ranked.sort(key=lambda pair: pair[0])  # сортировка устойчива: внутри группы порядок создания (прямая — перед обратной)
    return [row for _rank, row in ranked]


def _stack_membership(session: Session) -> tuple[dict[str, str], dict[str, int]]:
    """(id устройства -> id стека, id устройства -> позиция в стеке)."""
    stack_of: dict[str, str] = {}
    position_of: dict[str, int] = {}
    for member in session.scalars(select(DeviceStackMember)).all():
        stack_of[member.physical_device_id] = member.stack_id
        position_of[member.physical_device_id] = member.position
    return stack_of, position_of


def _ordered_devices(devices: Iterable[Any], stack_of: dict[str, str], position_of: dict[str, int]) -> list[Any]:
    """Порядок создания; участники стека идут подряд на месте самого раннего из них."""
    devices = list(devices)
    anchor: dict[str, datetime] = {}
    for dev in devices:
        cluster = stack_of.get(dev.id, dev.id)
        created = _naive(dev.created_at)
        anchor[cluster] = min(anchor.get(cluster, created), created)
    return sorted(
        devices,
        key=lambda dev: (
            anchor[stack_of.get(dev.id, dev.id)],
            stack_of.get(dev.id, dev.id),
            position_of.get(dev.id, 0),
            _naive(dev.created_at),
            _device_label(dev).casefold(),
            dev.serial_number,
        ),
    )


def _vlan_groups(devices: list[Any], stack_of: dict[str, str], d: ReportData) -> list[VlanGroup]:
    """Группы таблицы VLAN: одна на отдельное устройство или стек; устройства без VLAN в таблицу не попадают."""
    groups: list[VlanGroup] = []
    for members in _cluster_members(devices, stack_of).values():
        rows = _vlan_rows(members, d)
        if rows:
            groups.append(VlanGroup(title=_vlan_group_title(members, d), rows=rows))
    return groups


def _cluster_members(devices: list[Any], stack_of: dict[str, str]) -> dict[str, list[Any]]:
    """Устройства по кластерам: участники стека вместе, остальные по одному. ``devices`` уже упорядочены — стек остаётся на месте первого
    участника."""
    clusters: dict[str, list[Any]] = {}
    for dev in devices:
        clusters.setdefault(stack_of.get(dev.id, dev.id), []).append(dev)
    return clusters


def _addressing(link: Any) -> str:
    """Адресация VLAN устройства: ``IP/префикс``, а без длины префикса — один IP; без IP — пусто."""
    if not link.ip_address:
        return ""
    return f"{link.ip_address}/{link.prefix_length}" if link.prefix_length is not None else link.ip_address


def _vlan_rows(members: list[Any], d: ReportData) -> list[VlanRow]:
    """Уникальные строки (VLAN, имя, адресация) всех участников кластера, по номеру VLAN, естественному порядку адреса и имени."""
    rows: dict[tuple[int, str, str], VlanRow] = {}
    for dev in members:
        for link in d.device_vlan_by_device.get(dev.id, []):
            vlan = d.vlan_map.get(link.vlan_id)
            if not vlan:
                continue
            addressing = _addressing(link)
            rows.setdefault((vlan.vlan_id, vlan.name, addressing), VlanRow(str(vlan.vlan_id), vlan.name, addressing))
    return [rows[key] for key in sorted(rows, key=lambda k: (k[0], _natural(k[2]), k[1]))]


def _vlan_group_title(members: list[Any], d: ReportData) -> str:
    """Заголовок группы: ``<тип> <наименование> (<системные имена>) (<серийные номера>)``."""
    first = members[0]
    device_type = d.device_types.get(first.device_type_id)
    names = list(dict.fromkeys(_device_label(m) for m in members if clean_system_name(m.system_name)))
    serials = ", ".join(dict.fromkeys(m.serial_number for m in members))
    base_name = equipment_name(first, d)
    type_name = device_type.name if device_type else ""
    if type_name and base_name.casefold().startswith(type_name.casefold()):
        type_name = ""  # тип уже вписан в наименование («Маршрутизатор, Huawei AR651»)
    title = " ".join(part for part in (type_name, base_name) if part)
    if names:
        title += f" ({', '.join(names)})"
    return title + f" ({serials})"


def _management_ips(dev: Any, d: ReportData) -> list[str]:
    mgmt_ifaces = [i for i in d.ifaces_by_device.get(dev.id, []) if i.is_management]
    mgmt_vlans = [x for x in d.device_vlan_by_device.get(dev.id, []) if x.is_management]
    mgmt_subs = [x for x in d.subs_by_device.get(dev.id, []) if x.is_management]
    _ports, ips = device_management_ports_and_ips(
        mgmt_ifaces,
        d.ips_by_iface,
        mgmt_vlans,
        d.vlan_map,
        management_subinterfaces=mgmt_subs,
        ips_by_subinterface=d.ips_by_sub,
    )
    return list(dict.fromkeys(ip.split("/", 1)[0] for ip in ips))


def _equipment_rows(devices: list[Any], d: ReportData) -> list[EquipmentRow]:
    def placement_of(dev: Any) -> tuple[str, tuple[Optional[str], Optional[str]]]:
        room = d.rooms.get(dev.room_id)
        building = d.buildings.get(dev.building_id)
        label = (room.name if room else "") or (building.name if building else "")
        return label, (dev.building_id, dev.room_id)

    # Устройства одного помещения — подряд (иначе ячейку «Место размещения» не объединить), помещения
    # идут в порядке первого появления.
    first_seen: dict[tuple[Optional[str], Optional[str]], int] = {}
    for dev in devices:
        first_seen.setdefault(placement_of(dev)[1], len(first_seen))
    grouped = sorted(devices, key=lambda dev: first_seen[placement_of(dev)[1]])

    rows = []
    for dev in grouped:
        label, key = placement_of(dev)
        rows.append(
            EquipmentRow(
                name=equipment_name(dev, d),
                serial_number=dev.serial_number,
                system_name=clean_system_name(dev.system_name),
                management_ips=_management_ips(dev, d),
                placement=label,
                placement_key=key,
            )
        )
    return rows


def collect_structural_appendix(
    session: Session, structural_unit_ids: Optional[list[str]] = None, *, include_reverse_links: bool = False
) -> AppendixData:
    """Собирает данные трёх таблиц приложения. structural_unit_ids — тот же необязательный фильтр по
    структурным единицам, что и у регламентированного отчёта; include_reverse_links — добавить в таблицу 1
    обратные строки линий связи (как в Excel-отчёте).

    Пример: collect_structural_appendix(session, include_reverse_links=True).links"""
    d = load_report_data(session, None, structural_unit_ids)
    stack_of, position_of = _stack_membership(session)
    devices = _ordered_devices(d.devices, stack_of, position_of)
    return AppendixData(
        links=_link_rows(d, include_reverse_links),
        vlan_groups=_vlan_groups(devices, stack_of, d),
        equipment=_equipment_rows(devices, d),
    )
