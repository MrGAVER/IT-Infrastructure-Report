"""Перенос на другое устройство и отвязка ВМ, контейнеров и размещений ИС — перед удалением устройства.

ВМ, контейнеры и информационные системы — самостоятельные записи: удаление устройства их не удаляет, а блокируется, пока они на нём
размещены (services/device_deletion.py). Отсюда два действия над выбранными записями, сразу над группой:

- move — перенести на другое устройство: у ВМ и контейнера меняется хост, у размещения ИС — устройство-источник;
- unbind — отвязать: у ВМ и контейнера хост очищается, размещение ИС на этом устройстве удаляется (сама ИС остаётся).

Отвязанная запись остаётся в реестре и попадает в проверку данных: «ВМ не привязана к физическому устройству», «Контейнер не привязан
ни к ВМ, ни к устройству», «У ИС не указано размещение» (services/consistency) — отсюда она видна в «Готовности отчёта».
Одна транзакция на весь запрос; каждая изменённая запись пишется в журнал аудита.
Пример: resolve_device_dependents(device_id, {"action": "unbind", "vm_ids": [...]}, session).
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..constants import AuditAction, OwnerType, SourceType
from ..models import Container, InformationSystem, InformationSystemSource, IPAddress, PhysicalDevice, VirtualMachine
from .crud.audit_log import audit
from .device_label import device_label
from .validation import validate_vm_host
from .db_locks import lock_for_write


def _unique(ids: list[str]) -> list[str]:
    return list(dict.fromkeys(ids))


def _owned(model: type, ids: list[str], device_id: str, noun: str, session: Session) -> list[Any]:
    """Записи model с данными id, размещённые именно на этом устройстве. 422, если какой-то id чужой или не найден: перенос по
    устаревшему списку (запись уже перенесли в другой вкладке) не должен молча затронуть записи, которых пользователь не видел."""
    if not ids:
        return []
    rows = list(session.scalars(select(model).where(model.id.in_(ids), model.physical_device_id == device_id)).all())
    missing = set(ids) - {row.id for row in rows}
    if missing:
        raise HTTPException(
            422, f"{noun}: {len(missing)} запис. не размещены на этом устройстве (возможно, уже перенесены). Обновите окно."
        )
    return rows


def _unbind_information_system_source(source: InformationSystemSource, session: Session) -> None:
    """Размещение ИС удаляется вместе со своими IP-адресами (у источника устройства их обычно нет, но связь та же, что при правке ИС)."""
    session.execute(delete(IPAddress).where(IPAddress.owner_type == OwnerType.INFORMATION_SYSTEM_SOURCE, IPAddress.owner_id == source.id))
    session.delete(source)


def _move_target(payload: dict[str, Any], device_id: str, with_vms: bool, session: Session) -> PhysicalDevice:
    """Устройство, на которое переносят (action=move); 422, если оно не выбрано, то же самое или не подходит для ВМ."""
    target_id = payload.get("target_device_id")
    if not target_id:
        raise HTTPException(422, "Не выбрано устройство, на которое нужно перенести записи")
    if target_id == device_id:
        raise HTTPException(422, "Записи уже размещены на этом устройстве")
    target = session.get(PhysicalDevice, target_id)
    if target is None:
        raise HTTPException(422, "Выбранное физическое устройство не найдено")
    if with_vms:
        validate_vm_host({"physical_device_id": target_id}, session)  # то же правило, что в форме ВМ: только сервер или СХД
    return target


def _placements(system_ids: list[str], device_id: str, session: Session) -> list[InformationSystemSource]:
    """Размещения выбранных ИС на этом устройстве. 422, если у какой-то ИС его уже нет (запись изменили в другой вкладке)."""
    if not system_ids:
        return []
    sources = list(
        session.scalars(
            select(InformationSystemSource).where(
                InformationSystemSource.source_type == SourceType.DEVICE,
                InformationSystemSource.owner_id == device_id,
                InformationSystemSource.information_system_id.in_(system_ids),
            )
        ).all()
    )
    if set(system_ids) - {source.information_system_id for source in sources}:
        raise HTTPException(
            422, "Информационные системы: часть выбранных не размещена на этом устройстве (возможно, уже перенесена). Обновите окно."
        )
    return sources


def _write_audit(vms: list[Any], containers: list[Any], system_ids: list[str], verb: str, session: Session) -> None:
    names = {system.id: system.name for system in session.scalars(select(InformationSystem).where(InformationSystem.id.in_(system_ids)))}
    for vm in vms:
        audit(session, "vms", vm.id, AuditAction.UPDATE, f"ВМ «{vm.name}»: {verb}")
    for container in containers:
        audit(session, "containers", container.id, AuditAction.UPDATE, f"Контейнер «{container.name}»: {verb}")
    for system_id in system_ids:
        audit(session, "information-systems", system_id, AuditAction.UPDATE, f"ИС «{names.get(system_id, system_id)}»: {verb}")


def resolve_device_dependents(device_id: str, payload: dict[str, Any], session: Session) -> dict[str, Any]:
    lock_for_write(session)
    device = session.get(PhysicalDevice, device_id)
    if device is None:
        raise HTTPException(404, "Устройство не найдено")
    vm_ids = _unique(payload.get("vm_ids") or [])
    container_ids = _unique(payload.get("container_ids") or [])
    system_ids = _unique(payload.get("information_system_ids") or [])
    if not (vm_ids or container_ids or system_ids):
        raise HTTPException(422, "Не выбрано ни одной записи")
    target = _move_target(payload, device_id, bool(vm_ids), session) if payload["action"] == "move" else None

    vms = _owned(VirtualMachine, vm_ids, device_id, "Виртуальные машины", session)
    containers = _owned(Container, container_ids, device_id, "Контейнеры", session)
    sources = _placements(system_ids, device_id, session)

    here = device_label(device, fallback=device.id)
    verb = f"размещение: «{here}» → «{device_label(target, fallback=target.id)}»" if target else f"отвязано от устройства «{here}»"
    for record in (*vms, *containers):
        record.physical_device_id = target.id if target else None
    for source in sources:
        if target:
            source.owner_id = target.id
        else:
            _unbind_information_system_source(source, session)
    session.flush()
    _write_audit(vms, containers, system_ids, verb, session)
    session.commit()
    return {"action": payload["action"], "vms": len(vms), "containers": len(containers), "information_systems": len(system_ids)}
