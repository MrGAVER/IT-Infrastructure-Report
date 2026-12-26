"""Удаление информационной системы вместе с вложенными данными и предпросмотр: что будет удалено.

Сценарий тот же, что у физического устройства (services/device_deletion.py):

1. build_information_system_deletion_plan() — только чтение: два списка.
   «delete» — строки самой ИС: связи с подразделениями, протоколы, размещения и источники данных, заданные вручную адреса,
   связи со справочником размещения;
   «detach» — устройства, ВМ и контейнеры, на которых ИС размещена: они остаются в реестре и лишь перестают быть её размещением.
2. delete_information_system_cascade() — удаление одной транзакцией: при любой ошибке откат целиком. Перед удалением самой ИС
   вызывается assert_deletable(): ссылка, о которой этот модуль не знает (новая таблица с FK на ИС), отклоняет удаление (409).

«blockers», в отличие от устройства, нет: самостоятельных записей, зависящих от ИС, не существует.
Пример: plan = build_information_system_deletion_plan(system_id, session); delete_information_system_cascade(system_id, session).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..constants import AuditAction, SourceType
from ..models import InformationSystem, InformationSystemSource
from .crud.audit_log import audit, describe_record
from .crud.deletion import assert_deletable
from .crud.information_system import _LINKED_TABLE_SPECS, _delete_source
from .db_locks import lock_for_write
from .deletion_plan import PlanEntry, non_empty, plan_entry, summarize
from .deletion_snapshot import collect_snapshot, ensure_unchanged, fingerprint, snapshot_json
from .device_label import device_label
from .integrity import integrity_error_response
from .serialization import _load_information_systems_links

_RESOURCE = "information-systems"
# Вид размещения → (подпись одной записи, ключ и заголовок строки «detach»).
_OWNER_KINDS: dict[str, tuple[str, str, str]] = {
    SourceType.DEVICE: ("Устройство", "devices", "Физические устройства"),
    SourceType.VM: ("ВМ", "vms", "Виртуальные машины"),
    SourceType.CONTAINER: ("Контейнер", "containers", "Контейнеры"),
}


def _get_system(system_id: str, session: Session) -> InformationSystem:
    system = session.get(InformationSystem, system_id)
    if system is None:
        raise HTTPException(404, "Информационная система не найдена")
    return system


def _source_label(source: InformationSystemSource, owners: dict[str, str], ips: Sequence[str]) -> str:
    """«ВМ «app-01»» или «Вручную: внешний шлюз» — по подписи понятно, какая строка размещения исчезнет."""
    kind = _OWNER_KINDS.get(source.source_type)
    if kind is None:
        return f"Вручную: {source.purpose or source.role or ', '.join(ips) or 'без описания'}"
    return f"{kind[0]} «{owners.get(source.owner_id or '', 'не найдено')}»"


def build_information_system_deletion_plan(system_id: str, session: Session) -> dict[str, Any]:
    """Предпросмотр удаления ИС (только чтение). Пустые строки в ответ не попадают; token — отпечаток удаляемого."""
    system = _get_system(system_id, session)
    # Отпечаток снимается ДО чтения плана: изменение между ними даст 409 при удалении, а не молчаливое удаление непоказанного.
    token = fingerprint(collect_snapshot(system, session))
    return {**_describe_plan(system, session), "token": token}


def _describe_plan(system: InformationSystem, session: Session) -> dict[str, Any]:
    system_id = system.id
    links = _load_information_systems_links([system], session)
    sources = links.source_by_is.get(system_id, [])
    owners = {
        **{d.id: device_label(d, fallback=d.id) for d in links.device_map.values()},
        **{v.id: v.name or v.id for v in links.vm_map.values()},
        **{c.id: c.name or c.id for c in links.cont_map.values()},
    }
    ips_by_source = {s.id: [ip.ip_address for ip in links.source_ips_by_source.get(s.id, [])] for s in sources}

    departments = [links.dep_map.get(x.department_id) for x in links.dep_by_is.get(system_id, [])]
    protocols = [links.proto_map.get(x.protocol_catalog_id) for x in links.proto_by_is.get(system_id, [])]
    placements = [links.placement_map.get(x.placement_asset_id) for x in links.placement_by_is.get(system_id, [])]
    to_delete = [
        plan_entry("departments", "Связи с подразделениями", sorted(d.name if d else "?" for d in departments)),
        plan_entry("protocols", "Протоколы передачи данных", sorted(f"{p.protocol_type}/{p.port}" if p else "?" for p in protocols)),
        plan_entry(
            "sources",
            "Размещения и источники данных",
            sorted(_source_label(s, owners, ips_by_source[s.id]) for s in sources),
        ),
        plan_entry("source_ips", "Адреса, заданные вручную", sorted(ip for ips in ips_by_source.values() for ip in ips)),
        plan_entry("placement_assets", "Связи со справочником размещения", sorted(p.name if p else "?" for p in placements)),
    ]

    to_detach: list[PlanEntry] = []
    for source_type, (_, key, label) in _OWNER_KINDS.items():
        owner_ids = {s.owner_id for s in sources if s.source_type == source_type and s.owner_id in owners}
        to_detach.append(plan_entry(key, label, sorted(owners[owner_id] for owner_id in owner_ids)))

    return {
        "system": {"id": system.id, "name": system.name},
        "delete": non_empty(to_delete),
        "detach": non_empty(to_detach),
    }


def delete_information_system_cascade(system_id: str, session: Session, plan_token: str | None = None) -> dict[str, str]:
    """Удаляет ИС и всё, что показал предпросмотр в «delete». Одна транзакция, одна запись в журнале аудита со снимком удалённого.

    409 (STALE_RECORD), если plan_token предпросмотра устарел; ничего не изменено."""
    lock_for_write(session)
    system = _get_system(system_id, session)
    plan = _describe_plan(system, session)
    snapshot = collect_snapshot(system, session)
    ensure_unchanged(snapshot, plan_token)
    snapshot_text = snapshot_json(system, snapshot, session)  # до удаления: потом названия связанных записей не прочитать
    details = f"Удаление записи: {describe_record(system)}. Вместе с ней: {summarize(plan['delete']) or 'вложенных данных нет'}"
    try:
        sources = session.scalars(select(InformationSystemSource).where(InformationSystemSource.information_system_id == system_id))
        for source in sources.all():
            _delete_source(source, session)  # ORM-удаление вместе с IP: массовый delete() источников запрещён (integrity.py)
        for _, model in _LINKED_TABLE_SPECS:
            session.execute(delete(model).where(model.information_system_id == system_id))
        session.flush()
        assert_deletable(_RESOURCE, system_id, session)
        session.delete(system)
        session.flush()
        audit(session, _RESOURCE, system_id, AuditAction.DELETE, details, snapshot=snapshot_text)
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise integrity_error_response(_RESOURCE, exc) from exc
    except Exception:
        session.rollback()
        raise
    return {"status": "deleted", "id": system_id}
