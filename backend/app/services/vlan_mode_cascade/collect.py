"""Сбор области каскада: замыкание от порта-инициатора, VLAN портов и групп, неактивные порты, детали устройств."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from ...models import PhysicalDevice, VLAN
from ..port_vlans import effective_group_vlan_ids, effective_vlan_ids
from .model import _Change, _chunks, _Edited, _Loader, _MAX_LISTED, MAX_CASCADE_PORTS


def _collect_area(loader: _Loader, edited: _Edited, start_id: str, target: str) -> tuple[dict[str, str], dict[str, str]]:
    """Обход по уровням. Возвращает (меняемые порты, меняемые группы) — id/ключ -> прежний режим.

    Все участники меняемой группы попадают в область сами: группа отмечается на первом же
    обработанном порту из неё, а её участники ставятся в очередь и оцениваются уже с учётом этой
    отметки (режим порта != target или группа меняется)."""
    changed_ports: dict[str, str] = {}
    changed_groups: dict[str, str] = {}
    done: set[str] = set()
    frontier: list[str] = [start_id]
    while frontier:
        batch = [p for p in dict.fromkeys(frontier) if p not in done]
        if not batch:
            break
        done.update(batch)
        if len(done) > MAX_CASCADE_PORTS:
            raise HTTPException(
                422,
                f"Область изменения превышает {MAX_CASCADE_PORTS} портов — смените режим по частям: в самой группе "
                "или у отдельных устройств",
            )
        loader.load_ports(batch)
        loader.load_groups(key for p in batch if (key := edited.port_group_key(loader.ports[p])))
        new_groups: list[str] = []
        for port_id in batch:
            group = loader.managing_group(edited, loader.ports[port_id])
            if group is not None and group.mode != target and group.key not in changed_groups:
                changed_groups[group.key] = group.mode
                new_groups.append(group.key)
        loader.load_members(edited, new_groups)
        next_frontier: list[str] = [member for key in new_groups for member in loader.members[key]]
        propagate: list[str] = []
        for port_id in batch:
            port = loader.ports[port_id]
            group = loader.managing_group(edited, port)
            if edited.port_mode(port) != target or (group is not None and group.key in changed_groups):
                changed_ports[port_id] = edited.port_mode(port)
                propagate.append(port_id)
        loader.load_links(propagate)
        for port_id in propagate:
            next_frontier.extend(loader.active[port_id])
        frontier = next_frontier
    return changed_ports, changed_groups


def _vlans_sorted(vlan_ids: list[str], vlans: dict[str, VLAN]) -> list[str]:
    """По номеру VLAN; VLAN, которого нет в справочнике (id из черновика устарел), — в начало."""
    return sorted(vlan_ids, key=lambda v: (vlans[v].vlan_id if v in vlans else 0, v))


def _split_vlans(vlan_ids: list[str], vlans: dict[str, VLAN], target: str) -> tuple[list[str], list[str]]:
    """(остаются, снимаются). access: один VLAN с наименьшим номером; trunk: без изменений."""
    ordered = _vlans_sorted(vlan_ids, vlans)
    if target == "access" and len(ordered) > 1:
        return ordered[:1], ordered[1:]
    return ordered, []


def _vlan_ref(vlan_id: str, vlans: dict[str, VLAN]) -> dict[str, Any]:
    vlan = vlans.get(vlan_id)
    return {"id": vlan_id, "vlan_id": vlan.vlan_id if vlan else None, "name": vlan.name if vlan else ""}


def _short_list(names: list[str]) -> str:
    shown = ", ".join(names[:_MAX_LISTED])
    return shown + (f" и ещё {len(names) - _MAX_LISTED}" if len(names) > _MAX_LISTED else "")


def _index_group_members(change: _Change) -> None:
    """id порта -> ключ меняемой группы, в запись которой он входит."""
    for key in change.changed_groups:
        for member in change.loader.members[key]:
            change.group_of_port[member] = key


def _collect_group_vlans(change: _Change) -> None:
    """VLAN меняемых групп (до изменения): у группы редактируемого устройства — из черновика формы, у остальных — из БД."""
    loader = change.loader
    stored_groups: list[str] = []
    for key in change.changed_groups:
        info = loader.group_info(key)
        if info.vlan_ids is not None:
            change.group_vlans[key] = list(dict.fromkeys(info.vlan_ids))
        else:
            stored_groups.append(key)
    # VLAN сохранённых групп: выбранные связями или, при «Все VLAN», все VLAN их устройства (services/port_vlans.py).
    for group_id, ids in effective_group_vlan_ids([loader.groups[k] for k in stored_groups if k in loader.groups], loader.session).items():
        change.group_vlans.setdefault(group_id, []).extend(sorted(ids))


def _collect_port_vlans(change: _Change) -> None:
    """VLAN одиночных меняемых портов (до изменения) — из черновика формы или из БД; порты групп сюда не входят."""
    loader, edited = change.loader, change.edited
    stored_ports: list[str] = []
    for port_id in change.changed_ports:
        if port_id in change.group_of_port:
            continue
        state = edited.port_state(loader.ports[port_id])
        if state is not None and state.vlan_ids is not None:
            change.port_vlans[port_id] = list(dict.fromkeys(state.vlan_ids))
        else:
            stored_ports.append(port_id)
    for port_id, ids in effective_vlan_ids(loader.session, stored_ports).items():
        change.port_vlans.setdefault(port_id, []).extend(sorted(ids))


def _load_vlans_and_devices(change: _Change) -> None:
    """Справочные строки VLAN, упомянутых в области, и устройства меняемых портов."""
    session, loader = change.loader.session, change.loader
    vlan_ids = {v for ids in change.group_vlans.values() for v in ids} | {v for ids in change.port_vlans.values() for v in ids}
    for chunk in _chunks(list(vlan_ids)):
        for vlan in session.scalars(select(VLAN).where(VLAN.id.in_(chunk))).all():
            change.vlans[vlan.id] = vlan
    device_ids = {loader.ports[p].physical_device_id for p in change.changed_ports}
    for chunk in _chunks(list(device_ids)):
        for device in session.scalars(select(PhysicalDevice).where(PhysicalDevice.id.in_(chunk))).all():
            change.devices[device.id] = device


def _find_inactive_ports(change: _Change) -> None:
    """Меняемые порты с неактивным подключением к порту в другом режиме — только для информирующего предупреждения."""
    loader, edited = change.loader, change.edited
    changed = list(change.changed_ports)
    loader.load_links(changed)
    ports_to_check = {there for p in changed for there in loader.inactive[p]}
    loader.load_ports(ports_to_check)
    for port_id in changed:
        if any(edited.port_mode(loader.ports[o]) != change.target for o in loader.inactive[port_id] if o in loader.ports):
            change.inactive_ports.add(port_id)


def _load_details(change: _Change) -> None:
    """Подгружает VLAN, устройства и неактивные подключения для уже посчитанной области. VLAN и
    имена у портов и групп редактируемого устройства берутся из черновика формы, у остальных — из БД."""
    _index_group_members(change)
    _collect_group_vlans(change)
    _collect_port_vlans(change)
    _load_vlans_and_devices(change)
    _find_inactive_ports(change)
