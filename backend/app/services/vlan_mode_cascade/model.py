"""Модель области каскада: константы, редактируемые порты и группы (черновик формы), загрузчик данных и результат расчёта."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ...models import Connection, DeviceInterface, InterfaceGroup, PhysicalDevice, VLAN


VLAN_MODES = ("access", "trunk")


# Предел области изменения: каскад по большой сети не должен превратиться в неуправляемую правку.
MAX_CASCADE_PORTS = 1000


# Порог, с которого в плане появляется предупреждение «область большая».
LARGE_CASCADE_PORTS = 100


# У SQLite/psycopg число параметров в IN ограничено — как в services/connection_review.py.
_CHUNK = 400


# Сколько имён портов перечисляется в одной записи аудита и одном предупреждении.
_MAX_LISTED = 12


def _chunks(items: list[str]) -> Iterable[list[str]]:
    for start in range(0, len(items), _CHUNK):
        yield items[start : start + _CHUNK]


@dataclass(frozen=True)
class _EditedPort:
    """Порт редактируемого устройства в черновике формы. Опущенные поля (None / group_given=False)
    означают «как в БД»."""

    mode: str
    group_given: bool = False
    group: str | None = None  # ключ группы: id сохранённой или временный ключ новой; None — порт вне групп
    vlan_ids: tuple[str, ...] | None = None
    name: str | None = None


@dataclass(frozen=True)
class _EditedGroup:
    """Группа редактируемого устройства в черновике формы (в т.ч. новая, ещё без записи в БД)."""

    mode: str  # '' — группа режимом не управляет
    vlan_ids: tuple[str, ...] | None = None
    name: str | None = None


@dataclass(frozen=True)
class _Edited:
    """Редактируемое устройство и его порты/группы в черновике формы (порты — по id, группы — по ключу)."""

    device_id: str | None = None
    ports: dict[str, _EditedPort] = field(default_factory=dict)
    groups: dict[str, _EditedGroup] = field(default_factory=dict)

    def owns(self, port: DeviceInterface) -> bool:
        return bool(self.device_id) and port.physical_device_id == self.device_id

    def port_state(self, port: DeviceInterface) -> _EditedPort | None:
        return self.ports.get(port.id) if self.owns(port) else None

    def port_mode(self, port: DeviceInterface) -> str:
        state = self.port_state(port)
        return state.mode if state else port.vlan_mode

    def port_name(self, port: DeviceInterface) -> str:
        state = self.port_state(port)
        return state.name if state and state.name is not None else port.name

    def port_group_key(self, port: DeviceInterface) -> str | None:
        """Ключ группы порта: у порта формы — по черновику (если передан), иначе — по БД."""
        state = self.port_state(port)
        return state.group if state is not None and state.group_given else port.group_id


@dataclass
class _GroupInfo:
    """Группа в том виде, в каком её видит каскад: из БД, а у редактируемого устройства — из черновика."""

    key: str  # id группы; у новой группы формы — её временный ключ
    name: str
    device_id: str
    mode: str  # '' — группа режимом не управляет
    vlan_ids: list[str] | None  # None — взять из БД (подгрузится в _load_details)
    deferred: bool  # группа редактируемого устройства: сервер её не пишет
    members: list[str] = field(default_factory=list)


class _Loader:
    """Подгружает порты, группы и подключения пачками и кэширует их: обход по уровням делает по
    одному IN-запросу на уровень, а не по запросу на каждый порт."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.ports: dict[str, DeviceInterface] = {}
        self.groups: dict[str, InterfaceGroup] = {}  # группы из БД
        self.infos: dict[str, _GroupInfo | None] = {}
        self.members: dict[str, list[str]] = {}
        self.active: dict[str, list[str]] = {}
        self.inactive: dict[str, list[str]] = {}
        self._probed_groups: set[str] = set()
        self._db_members: dict[str, list[str]] = {}

    def load_ports(self, ids: Iterable[str]) -> None:
        missing = [i for i in dict.fromkeys(ids) if i not in self.ports]
        for chunk in _chunks(missing):
            for port in self.session.scalars(select(DeviceInterface).where(DeviceInterface.id.in_(chunk))).all():
                self.ports[port.id] = port

    def load_groups(self, keys: Iterable[str]) -> None:
        """Ключ — id группы из БД либо временный ключ новой группы формы (его в БД нет, это не ошибка)."""
        missing = [k for k in dict.fromkeys(keys) if k not in self._probed_groups]
        self._probed_groups.update(missing)
        for chunk in _chunks(missing):
            for group in self.session.scalars(select(InterfaceGroup).where(InterfaceGroup.id.in_(chunk))).all():
                self.groups[group.id] = group

    def _build_info(self, edited: _Edited, key: str) -> _GroupInfo | None:
        group = self.groups.get(key)
        draft = edited.groups.get(key) if edited.device_id else None
        if group is not None and group.physical_device_id != edited.device_id:
            draft = None  # группа другого устройства: форма о ней ничего не знает
        if draft is None:
            if group is None:
                return None  # нет ни группы, ни черновика: такой группы каскад не знает
            device_id = group.physical_device_id
            mode, name, vlan_ids = group.vlan_mode or "", group.name, None
        else:
            device_id = group.physical_device_id if group is not None else str(edited.device_id)
            mode = draft.mode
            name = draft.name if draft.name is not None else (group.name if group is not None else "")
            # VLAN не переданы: у сохранённой группы берутся из БД, у новой их ещё нет.
            vlan_ids = list(draft.vlan_ids) if draft.vlan_ids is not None else ([] if group is None else None)
        return _GroupInfo(key=key, name=name, device_id=device_id, mode=mode, vlan_ids=vlan_ids, deferred=device_id == edited.device_id)

    def managing_group(self, edited: _Edited, port: DeviceInterface) -> _GroupInfo | None:
        """Группа порта, если она ЗАДАЁТ режим; иначе None. Группы должны быть подгружены (load_groups)."""
        key = edited.port_group_key(port)
        if not key:
            return None
        if key not in self.infos:
            self.infos[key] = self._build_info(edited, key)
        info = self.infos[key]
        if info is None or not info.mode:
            return None
        if edited.owns(port) != info.deferred:
            return None  # порт формы ссылается на группу другого устройства (или наоборот) — такой группы для него нет
        return info

    def group_info(self, key: str) -> _GroupInfo:
        """Описание группы, которую каскад уже признал управляющей режимом (managing_group): None здесь — ошибка вызывающего кода.

        Явная проверка вместо ``assert``: assert исчезает при запуске с ``python -O``, и тогда на месте понятной ошибки был бы
        ``AttributeError`` где-то дальше по плану."""
        info = self.infos.get(key)
        if info is None:
            raise LookupError(f"Группа {key!r} не подготовлена каскадом: сначала нужен managing_group")
        return info

    def load_members(self, edited: _Edited, keys: Iterable[str]) -> None:
        """Участники групп: у группы из БД — её порты; у группы редактируемого устройства порты, переданные
        в форме, определяет черновик, остальные — БД."""
        wanted = [k for k in dict.fromkeys(keys) if k not in self.members]
        db_keys = [k for k in wanted if k in self.groups and k not in self._db_members]
        for chunk in _chunks(db_keys):
            found: dict[str, list[str]] = {k: [] for k in chunk}
            for port in self.session.scalars(
                select(DeviceInterface).where(DeviceInterface.group_id.in_(chunk)).order_by(DeviceInterface.name)
            ).all():
                self.ports[port.id] = port
                found[port.group_id].append(port.id)
            self._db_members.update(found)
        for key in wanted:
            info = self.group_info(key)
            ids = list(self._db_members.get(key, []))
            if info.deferred:
                ids = [p for p in ids if p not in edited.ports or not edited.ports[p].group_given]
                ids += [p for p, state in edited.ports.items() if state.group_given and state.group == key]
                self.load_ports(ids)
                ids = [p for p in dict.fromkeys(ids) if p in self.ports and self.ports[p].physical_device_id == edited.device_id]
                ids.sort(key=lambda p: (edited.port_name(self.ports[p]), p))
            self.members[key] = ids

    def load_links(self, port_ids: Iterable[str]) -> None:
        wanted = [p for p in dict.fromkeys(port_ids) if p not in self.active]
        for chunk in _chunks(wanted):
            requested = set(chunk)
            for port_id in chunk:
                self.active[port_id] = []
                self.inactive[port_id] = []
            connections = self.session.scalars(
                select(Connection).where(or_(Connection.source_interface_id.in_(chunk), Connection.destination_interface_id.in_(chunk)))
            ).all()
            for conn in connections:
                bucket = self.active if conn.is_active else self.inactive
                for here, there in (
                    (conn.source_interface_id, conn.destination_interface_id),
                    (conn.destination_interface_id, conn.source_interface_id),
                ):
                    if here in requested:
                        bucket[here].append(there)


@dataclass
class _Change:
    """Результат расчёта: что именно меняется (внутреннее представление, из него строится план)."""

    target: str
    start_id: str
    edited: _Edited
    loader: _Loader
    changed_ports: dict[str, str] = field(default_factory=dict)  # id порта -> прежний режим
    changed_groups: dict[str, str] = field(default_factory=dict)  # ключ группы -> прежний режим
    group_of_port: dict[str, str] = field(default_factory=dict)  # id порта -> ключ меняемой группы, в запись которой он входит
    group_vlans: dict[str, list[str]] = field(default_factory=dict)  # ключ группы -> id VLAN (до изменения)
    port_vlans: dict[str, list[str]] = field(default_factory=dict)  # id порта -> id VLAN (до изменения), только одиночные порты
    vlans: dict[str, VLAN] = field(default_factory=dict)
    devices: dict[str, PhysicalDevice] = field(default_factory=dict)
    inactive_ports: set[str] = field(default_factory=set)
    plan: dict[str, Any] = field(default_factory=dict)
