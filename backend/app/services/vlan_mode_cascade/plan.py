"""План каскада для показа и его хеш: что изменится у групп, портов и устройств. Предупреждения — plan_warnings.py."""

from __future__ import annotations

from typing import Any
import hashlib
import json

from ..device_label import device_label
from .collect import _split_vlans, _vlan_ref, _vlans_sorted
from .model import _Change
from .plan_warnings import plan_warnings


def _vlan_changes(change: _Change, before: list[str]) -> dict[str, list[dict[str, Any]]]:
    """VLAN порта или группы до смены режима, после неё и снимаемые."""
    after, dropped = _split_vlans(before, change.vlans, change.target)
    return {
        "vlans_before": [_vlan_ref(v, change.vlans) for v in _vlans_sorted(before, change.vlans)],
        "vlans_after": [_vlan_ref(v, change.vlans) for v in after],
        "dropped_vlans": [_vlan_ref(v, change.vlans) for v in dropped],
    }


def _by_device_and_name(entry: dict[str, Any]) -> tuple[str, str]:
    return entry["device_name"], entry["name"]


def _group_entries(change: _Change) -> list[dict[str, Any]]:
    loader = change.loader
    entries: list[dict[str, Any]] = []
    for key, from_mode in change.changed_groups.items():
        info = loader.group_info(key)
        entries.append(
            {
                "id": key,
                "name": info.name,
                "device_id": info.device_id,
                "device_name": device_label(change.devices.get(info.device_id)),
                "deferred": info.deferred,
                "from_mode": from_mode,
                "to_mode": change.target,
                "ports": [{"id": m, "name": change.edited.port_name(loader.ports[m])} for m in loader.members[key]],
                **_vlan_changes(change, change.group_vlans.get(key, [])),
            }
        )
    return sorted(entries, key=_by_device_and_name)


def _port_entries(change: _Change) -> list[dict[str, Any]]:
    """Одиночные порты: порт меняемой группы входит в её запись."""
    entries: list[dict[str, Any]] = []
    for pid, from_mode in change.changed_ports.items():
        if pid in change.group_of_port:
            continue
        port = change.loader.ports[pid]
        entries.append(
            {
                "id": pid,
                "name": change.edited.port_name(port),
                "device_id": port.physical_device_id,
                "device_name": device_label(change.devices.get(port.physical_device_id)),
                "deferred": change.edited.owns(port),
                "from_mode": from_mode,
                "to_mode": change.target,
                **_vlan_changes(change, change.port_vlans.get(pid, [])),
            }
        )
    return sorted(entries, key=_by_device_and_name)


def _device_entries(change: _Change, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Затронутые устройства со счётчиками портов и групп, по имени."""
    devices: dict[str, dict[str, Any]] = {}
    for pid in change.changed_ports:
        port = change.loader.ports[pid]
        entry = devices.setdefault(
            port.physical_device_id,
            {
                "id": port.physical_device_id,
                "name": device_label(change.devices.get(port.physical_device_id)),
                "deferred": change.edited.owns(port),
                "port_count": 0,
                "group_count": 0,
            },
        )
        entry["port_count"] += 1
    for group in groups:
        devices[group["device_id"]]["group_count"] += 1
    return sorted(devices.values(), key=lambda d: d["name"])


def _totals(change: _Change, groups: list[dict[str, Any]], ports: list[dict[str, Any]], devices: list[dict[str, Any]]) -> dict[str, int]:
    deferred_ports = sum(d["port_count"] for d in devices if d["deferred"])
    return {
        "ports": len(change.changed_ports),
        "devices": len(devices),
        "groups": len(groups),
        "deferred_ports": deferred_ports,
        "immediate_ports": len(change.changed_ports) - deferred_ports,
        "immediate_devices": sum(1 for d in devices if not d["deferred"]),
        "dropped_vlans": sum(len(entry["dropped_vlans"]) for entry in groups + ports),
    }


def _build_plan(change: _Change) -> dict[str, Any]:
    groups = _group_entries(change)
    ports = _port_entries(change)
    devices = _device_entries(change, groups)
    plan: dict[str, Any] = {
        "target_mode": change.target,
        "start_interface_id": change.start_id,
        "edited_device_id": change.edited.device_id,
        "empty": not change.changed_ports,
        "groups": groups,
        "ports": ports,
        "devices": devices,
        "totals": _totals(change, groups, ports, devices),
    }
    plan["warnings"] = plan_warnings(plan, change)
    plan["hash"] = _plan_hash(plan)
    return plan


def _plan_hash(plan: dict[str, Any]) -> str:
    """Отпечаток того, что будет записано: цель, редактируемое устройство и для каждой группы/порта
    прежний/новый режим и итоговые VLAN. Предупреждения и подписи в него не входят."""
    material = {
        "target": plan["target_mode"],
        "start": plan["start_interface_id"],
        "edited": plan["edited_device_id"],
        "groups": sorted(
            (g["id"], g["from_mode"], g["to_mode"], [v["id"] for v in g["vlans_after"]], [p["id"] for p in g["ports"]])
            for g in plan["groups"]
        ),
        "ports": sorted((p["id"], p["from_mode"], p["to_mode"], [v["id"] for v in p["vlans_after"]]) for p in plan["ports"]),
    }
    return hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:32]
