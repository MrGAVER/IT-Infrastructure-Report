"""План каскада для показа и его хеш: список изменений, предупреждения."""

from __future__ import annotations

from typing import Any
import hashlib
import json

from ..device_label import device_label
from .collect import _short_list, _split_vlans, _vlan_ref, _vlans_sorted
from .model import _Change, LARGE_CASCADE_PORTS


def _build_plan(change: _Change) -> dict[str, Any]:
    loader, target, edited = change.loader, change.target, change.edited
    groups_out: list[dict[str, Any]] = []
    for key, from_mode in change.changed_groups.items():
        info = loader.group_info(key)
        before = change.group_vlans.get(key, [])
        after, dropped = _split_vlans(before, change.vlans, target)
        groups_out.append(
            {
                "id": key,
                "name": info.name,
                "device_id": info.device_id,
                "device_name": device_label(change.devices.get(info.device_id)),
                "deferred": info.deferred,
                "from_mode": from_mode,
                "to_mode": target,
                "ports": [{"id": m, "name": edited.port_name(loader.ports[m])} for m in loader.members[key]],
                "vlans_before": [_vlan_ref(v, change.vlans) for v in _vlans_sorted(before, change.vlans)],
                "vlans_after": [_vlan_ref(v, change.vlans) for v in after],
                "dropped_vlans": [_vlan_ref(v, change.vlans) for v in dropped],
            }
        )
    ports_out: list[dict[str, Any]] = []
    for pid, from_mode in change.changed_ports.items():
        if pid in change.group_of_port:
            continue  # входит в запись своей группы
        port = loader.ports[pid]
        before = change.port_vlans.get(pid, [])
        after, dropped = _split_vlans(before, change.vlans, target)
        ports_out.append(
            {
                "id": pid,
                "name": edited.port_name(port),
                "device_id": port.physical_device_id,
                "device_name": device_label(change.devices.get(port.physical_device_id)),
                "deferred": edited.owns(port),
                "from_mode": from_mode,
                "to_mode": target,
                "vlans_before": [_vlan_ref(v, change.vlans) for v in _vlans_sorted(before, change.vlans)],
                "vlans_after": [_vlan_ref(v, change.vlans) for v in after],
                "dropped_vlans": [_vlan_ref(v, change.vlans) for v in dropped],
            }
        )
    groups_out.sort(key=lambda g: (g["device_name"], g["name"]))
    ports_out.sort(key=lambda p: (p["device_name"], p["name"]))
    devices_out: dict[str, dict[str, Any]] = {}
    for pid in change.changed_ports:
        port = loader.ports[pid]
        entry = devices_out.setdefault(
            port.physical_device_id,
            {
                "id": port.physical_device_id,
                "name": device_label(change.devices.get(port.physical_device_id)),
                "deferred": edited.owns(port),
                "port_count": 0,
                "group_count": 0,
            },
        )
        entry["port_count"] += 1
    for group in groups_out:
        devices_out[group["device_id"]]["group_count"] += 1
    devices = sorted(devices_out.values(), key=lambda d: d["name"])
    deferred_ports = sum(d["port_count"] for d in devices if d["deferred"])
    plan: dict[str, Any] = {
        "target_mode": target,
        "start_interface_id": change.start_id,
        "edited_device_id": edited.device_id,
        "empty": not change.changed_ports,
        "groups": groups_out,
        "ports": ports_out,
        "devices": devices,
        "totals": {
            "ports": len(change.changed_ports),
            "devices": len(devices),
            "groups": len(groups_out),
            "deferred_ports": deferred_ports,
            "immediate_ports": len(change.changed_ports) - deferred_ports,
            "immediate_devices": sum(1 for d in devices if not d["deferred"]),
            "dropped_vlans": sum(len(x["dropped_vlans"]) for x in groups_out + ports_out),
        },
    }
    plan["warnings"] = _warnings(plan, change)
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


def _warning(code: str, severity: str, text: str) -> dict[str, str]:
    return {"code": code, "severity": severity, "text": text}


def _warnings(plan: dict[str, Any], change: _Change) -> list[dict[str, str]]:
    """Предупреждения о последствиях — показываются пользователю ДО применения."""
    if plan["empty"]:
        return []
    totals, target = plan["totals"], plan["target_mode"]
    result: list[dict[str, str]] = []
    if totals["immediate_ports"]:
        result.append(
            _warning(
                "immediate",
                "warning",
                f"Изменения на других устройствах ({totals['immediate_ports']} портов на {totals['immediate_devices']} "
                "устройствах) применяются сразу и не отменяются кнопкой «Отмена» формы; они записываются в журнал аудита.",
            )
        )
    if totals["deferred_ports"]:
        result.append(
            _warning(
                "deferred",
                "info",
                f"Изменения на редактируемом устройстве ({totals['deferred_ports']} портов) попадут в форму и сохранятся только "
                "после нажатия «Сохранить». Если форму не сохранить, режим у соседей уже будет другим, и расхождения появятся "
                "снова.",
            )
        )
    if plan["groups"]:
        listed = _short_list([f"«{g['name']}» ({len(g['ports'])} портов, {g['device_name']})" for g in plan["groups"]])
        result.append(
            _warning(
                "groups",
                "warning",
                f"Режим порта задаётся группами, поэтому он изменится у всех портов группы, а не только у связанного порта: {listed}.",
            )
        )
    start_group = change.group_of_port.get(change.start_id)
    start_scope = {change.start_id} | (set(change.loader.members[start_group]) if start_group else set())
    beyond = [p for p in change.changed_ports if p not in start_scope]
    if beyond:
        beyond_devices = {change.loader.ports[p].physical_device_id for p in beyond}
        result.append(
            _warning(
                "cascade",
                "warning",
                "Чтобы на портах соседей не осталось расхождений, режим меняется и у связанных с ними портов: ещё "
                f"{len(beyond)} портов на {len(beyond_devices)} устройствах.",
            )
        )
    dropped = [(g["name"], g, v) for g in plan["groups"] + plan["ports"] for v in g["dropped_vlans"]]
    if dropped:
        listed = _short_list(
            [f"VLAN {v['vlan_id']} «{v['name']}» ({'группа' if 'ports' in g else 'порт'} «{owner}»)" for owner, g, v in dropped]
        )
        result.append(
            _warning(
                "vlans_dropped",
                "warning",
                "Режим access допускает у порта или группы не более одного VLAN: останется VLAN с наименьшим номером, будут "
                f"сняты {listed}. Это изменит VLAN ID и VLAN Name в отчётах (лист «Организация подключений») и на диаграммах.",
            )
        )
    if target == "trunk":
        result.append(
            _warning(
                "trunk",
                "info",
                "В режиме trunk остаются только уже назначенные VLAN — «все VLAN» автоматически не добавляются. При "
                "необходимости добавьте VLAN в группе или у порта.",
            )
        )
    if change.inactive_ports:
        result.append(
            _warning(
                "inactive",
                "info",
                f"Неактивные подключения не учитываются: у {len(change.inactive_ports)} изменяемых портов они ведут к "
                "портам с другим режимом.",
            )
        )
    if totals["ports"] > LARGE_CASCADE_PORTS:
        result.append(
            _warning("large", "warning", f"Область изменения большая — {totals['ports']} портов. Проверьте список перед применением.")
        )
    return result
