"""Разбор тела запроса каскада: режим и черновик редактируемого устройства (edited)."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from .model import _Edited, _EditedGroup, _EditedPort, VLAN_MODES


def parse_cascade_mode(mode: Any) -> str:
    # Публичный разбор для моделей запросов (api/port_config_schemas.py): правила остаются здесь, модели их только вызывают.
    if mode not in VLAN_MODES:
        raise HTTPException(422, "Режим порта должен быть 'access' или 'trunk'")
    return mode


def _vlan_id_list(raw: Any, where: str) -> tuple[str, ...] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or any(not isinstance(v, str) for v in raw):
        raise HTTPException(422, f"{where}: vlan_ids должен быть списком строк")
    return tuple(raw)


def _optional_text(raw: Any, where: str, field_name: str) -> str | None:
    if raw is not None and not isinstance(raw, str):
        raise HTTPException(422, f"{where}: {field_name} должно быть строкой")
    return raw


def _parse_edited_port(port_id: Any, raw: Any) -> _EditedPort:
    where = f"edited.ports[{port_id!r}]"
    if not isinstance(port_id, str) or not isinstance(raw, dict):
        raise HTTPException(422, f"{where} должен быть объектом {{mode, group?, vlan_ids?, name?}}")
    if raw.get("mode") not in VLAN_MODES:
        raise HTTPException(422, f"{where}: режим порта должен быть 'access' или 'trunk'")
    group = raw.get("group")
    if group is not None and not isinstance(group, str):
        raise HTTPException(422, f"{where}: group должна быть ключом группы или null")
    return _EditedPort(
        mode=raw["mode"],
        group_given="group" in raw,
        group=group or None,
        vlan_ids=_vlan_id_list(raw.get("vlan_ids"), where),
        name=_optional_text(raw.get("name"), where, "name"),
    )


def _parse_edited_group(key: Any, raw: Any) -> _EditedGroup:
    where = f"edited.groups[{key!r}]"
    if not isinstance(key, str) or not key or not isinstance(raw, dict):
        raise HTTPException(422, f"{where} должен быть объектом {{mode, vlan_ids?, name?}} с непустым ключом группы")
    if raw.get("mode") not in (*VLAN_MODES, ""):
        raise HTTPException(422, f"{where}: режим группы должен быть 'access', 'trunk' или пустым")
    return _EditedGroup(
        mode=raw["mode"], vlan_ids=_vlan_id_list(raw.get("vlan_ids"), where), name=_optional_text(raw.get("name"), where, "name")
    )


def parse_cascade_edited(raw: Any) -> _Edited:
    """edited = {device_id, ports: {id: {mode, group?, vlan_ids?, name?}}, groups: {ключ: {mode, vlan_ids?, name?}}}
    или null/отсутствует. group у порта — ключ группы формы (null — порт вне групп); группы формы — и
    сохранённые (ключ = id), и новые (временный ключ)."""
    if raw is None:
        return _Edited()
    if not isinstance(raw, dict) or not isinstance(raw.get("device_id"), str) or not raw["device_id"]:
        raise HTTPException(422, "Поле edited должно быть объектом с непустым device_id")
    # Не `or {}`: пустой список вместо объекта тоже должен отклоняться, а не молча становиться {}.
    ports = {} if raw.get("ports") is None else raw["ports"]
    groups = {} if raw.get("groups") is None else raw["groups"]
    if not isinstance(ports, dict) or not isinstance(groups, dict):
        raise HTTPException(422, "Поля edited.ports и edited.groups должны быть объектами")
    return _Edited(
        device_id=raw["device_id"],
        ports={port_id: _parse_edited_port(port_id, state) for port_id, state in ports.items()},
        groups={key: _parse_edited_group(key, state) for key, state in groups.items()},
    )
