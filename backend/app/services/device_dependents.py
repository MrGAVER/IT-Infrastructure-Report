"""Перенос на другое устройство и отвязка ВМ, контейнеров и размещений ИС — перед удалением устройства.

ВМ, контейнеры и информационные системы — самостоятельные записи: удаление устройства их не удаляет, а блокируется, пока они на нём
размещены (services/device_deletion.py). Отсюда два действия над выбранными записями, сразу над группой:

- move — перенести на другое устройство: у ВМ и контейнера меняется хост, у размещения ИС — устройство-источник;
- unbind — отвязать: у ВМ и контейнера хост очищается, размещение ИС на этом устройстве удаляется (сама ИС остаётся).

Отвязанная запись остаётся в реестре и попадает в проверку данных: «ВМ не привязана к физическому устройству», «Контейнер не привязан
ни к ВМ, ни к устройству», «У ИС не указано размещение» (services/consistency) — отсюда она видна в «Готовности отчёта».
Одна транзакция на весь запрос; каждая изменённая запись пишется в журнал аудита.
Тот же перенос и отвязка есть у ВМ (контейнеры и ИС) и контейнера (ИС).
Пример: resolve_dependents("devices", device_id, {"action": "unbind", "vm_ids": [...]}, session).
"""

from __future__ import annotations

from dataclasses import dataclass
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


@dataclass(frozen=True)
class _Host:
    """Запись, на которой что-то размещено. hosted: ключ запроса → (модель, колонка со ссылкой на хост, название для ошибки)."""

    model: type
    source_type: str  # вид размещения ИС
    here: str  # «на этом устройстве» — для сообщений
    not_found: str
    hosted: dict[str, tuple[type, str, str]]
    label: str  # «устройства», «ВМ», «контейнера» — для журнала аудита


_HOSTS = {
    "devices": _Host(
        PhysicalDevice,
        SourceType.DEVICE,
        "на этом устройстве",
        "Устройство не найдено",
        {
            "vm_ids": (VirtualMachine, "physical_device_id", "Виртуальные машины"),
            "container_ids": (Container, "physical_device_id", "Контейнеры"),
        },
        "устройства",
    ),
    "vms": _Host(
        VirtualMachine,
        SourceType.VM,
        "на этой ВМ",
        "Виртуальная машина не найдена",
        {"container_ids": (Container, "virtual_machine_id", "Контейнеры")},
        "ВМ",
    ),
    "containers": _Host(Container, SourceType.CONTAINER, "на этом контейнере", "Контейнер не найден", {}, "контейнера"),
}


def _unique(ids: list[str]) -> list[str]:
    return list(dict.fromkeys(ids))


def _name(record: Any) -> str:
    return device_label(record, fallback=record.id) if isinstance(record, PhysicalDevice) else record.name or record.id


def _owned(host: _Host, key: str, ids: list[str], host_id: str, session: Session) -> list[Any]:
    """Записи с данными id, размещённые именно на этом хосте. 422, если какой-то id чужой или не найден: перенос по
    устаревшему списку (запись уже перенесли в другой вкладке) не должен молча затронуть записи, которых пользователь не видел."""
    if not ids:
        return []
    model, column, noun = host.hosted[key]
    rows = list(session.scalars(select(model).where(model.id.in_(ids), getattr(model, column) == host_id)).all())
    missing = set(ids) - {row.id for row in rows}
    if missing:
        raise HTTPException(422, f"{noun}: {len(missing)} запис. не размещены {host.here} (возможно, уже перенесены). Обновите окно.")
    return rows


def _unbind_information_system_source(source: InformationSystemSource, session: Session) -> None:
    """Размещение ИС удаляется вместе со своими IP-адресами (у источника устройства их обычно нет, но связь та же, что при правке ИС)."""
    session.execute(delete(IPAddress).where(IPAddress.owner_type == OwnerType.INFORMATION_SYSTEM_SOURCE, IPAddress.owner_id == source.id))
    session.delete(source)


def _move_target(host: _Host, payload: dict[str, Any], host_id: str, session: Session) -> Any:
    """Запись, на которую переносят (action=move); 422, если она не выбрана, та же самая или не подходит для ВМ."""
    target_id = payload.get("target_id")
    if not target_id:
        raise HTTPException(422, "Не выбрано, куда перенести записи")
    if target_id == host_id:
        raise HTTPException(422, f"Записи уже размещены {host.here}")
    target = session.get(host.model, target_id)
    if target is None:
        raise HTTPException(422, "Выбранная для переноса запись не найдена")
    if host.model is PhysicalDevice and payload.get("vm_ids"):
        validate_vm_host({"physical_device_id": target_id}, session)  # то же правило, что в форме ВМ: только сервер или СХД
    return target


def _placements(host: _Host, system_ids: list[str], host_id: str, session: Session) -> list[InformationSystemSource]:
    """Размещения выбранных ИС на этом хосте. 422, если у какой-то ИС его уже нет (запись изменили в другой вкладке)."""
    if not system_ids:
        return []
    sources = list(
        session.scalars(
            select(InformationSystemSource).where(
                InformationSystemSource.source_type == host.source_type,
                InformationSystemSource.owner_id == host_id,
                InformationSystemSource.information_system_id.in_(system_ids),
            )
        ).all()
    )
    if set(system_ids) - {source.information_system_id for source in sources}:
        raise HTTPException(422, f"Информационные системы: часть выбранных не размещена {host.here}. Обновите окно.")
    return sources


def _refuse_duplicate_placement(host: _Host, system_ids: list[str], target_id: str, session: Session) -> None:
    """ИС не может быть дважды размещена на одной ВМ или контейнере (то же правило, что при сохранении формы ИС)."""
    if not system_ids or host.model is PhysicalDevice:
        return
    taken = session.scalar(
        select(InformationSystem.name)
        .join(InformationSystemSource, InformationSystemSource.information_system_id == InformationSystem.id)
        .where(
            InformationSystemSource.source_type == host.source_type,
            InformationSystemSource.owner_id == target_id,
            InformationSystem.id.in_(system_ids),
        )
    )
    if taken:
        raise HTTPException(422, f"ИС «{taken}» уже размещена там, куда вы переносите: отвяжите её вместо переноса")


def _write_audit(records: list[Any], system_ids: list[str], verb: str, session: Session) -> None:
    names = {system.id: system.name for system in session.scalars(select(InformationSystem).where(InformationSystem.id.in_(system_ids)))}
    for record in records:
        resource, noun = ("vms", "ВМ") if isinstance(record, VirtualMachine) else ("containers", "Контейнер")
        audit(session, resource, record.id, AuditAction.UPDATE, f"{noun} «{record.name}»: {verb}")
    for system_id in system_ids:
        audit(session, "information-systems", system_id, AuditAction.UPDATE, f"ИС «{names.get(system_id, system_id)}»: {verb}")


def resolve_dependents(host_kind: str, host_id: str, payload: dict[str, Any], session: Session) -> dict[str, Any]:
    """Перенос (move) или отвязка (unbind) выбранного с устройства, ВМ или контейнера одной транзакцией."""
    host = _HOSTS[host_kind]
    lock_for_write(session)
    owner = session.get(host.model, host_id)
    if owner is None:
        raise HTTPException(404, host.not_found)
    chosen = {key: _unique(payload.get(key) or []) for key in host.hosted}
    system_ids = _unique(payload.get("information_system_ids") or [])
    if not (system_ids or any(chosen.values())):
        raise HTTPException(422, "Не выбрано ни одной записи")
    target = _move_target(host, payload, host_id, session) if payload["action"] == "move" else None

    records = {key: _owned(host, key, ids, host_id, session) for key, ids in chosen.items()}
    sources = _placements(host, system_ids, host_id, session)
    if target:
        _refuse_duplicate_placement(host, system_ids, target.id, session)

    here = _name(owner)
    verb = f"размещение: «{here}» → «{_name(target)}»" if target else f"отвязано от {host.label} «{here}»"
    for key, rows in records.items():
        for record in rows:
            setattr(record, host.hosted[key][1], target.id if target else None)
    for source in sources:
        if target:
            source.owner_id = target.id
        else:
            _unbind_information_system_source(source, session)
    session.flush()
    _write_audit([record for rows in records.values() for record in rows], system_ids, verb, session)
    session.commit()
    return {
        "action": payload["action"],
        "vms": len(records.get("vm_ids", [])),
        "containers": len(records.get("container_ids", [])),
        "information_systems": len(system_ids),
    }
