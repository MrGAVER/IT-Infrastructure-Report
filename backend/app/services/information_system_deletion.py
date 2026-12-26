"""Удаление информационной системы вместе с вложенными данными и предпросмотр: что будет удалено.

Сценарий тот же, что у физического устройства (services/device_deletion.py):

1. Предпросмотр (cascade_delete.preview(INFORMATION_SYSTEM, …)) — два списка:
   «delete» — строки самой ИС: связи с подразделениями, протоколы, размещения и источники данных, заданные вручную адреса,
   связи со справочником размещения;
   «detach» — устройства, ВМ и контейнеры, на которых ИС размещена: они остаются в реестре и лишь перестают быть её размещением.
2. Удаление (cascade_delete.remove(INFORMATION_SYSTEM, …)) — одной транзакцией со снимком в журнале аудита.

«blockers», в отличие от устройства, нет: самостоятельных записей, зависящих от ИС, не существует.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..constants import SourceType
from ..models import InformationSystem, InformationSystemSource
from .crud.information_system import _LINKED_TABLE_SPECS, _delete_source
from .cascade_delete import CascadeKind, Sections
from .deletion_plan import PlanEntry, plan_entry
from .device_label import device_label
from .serialization import _load_information_systems_links

# Вид размещения → (подпись одной записи, ключ и заголовок строки «detach»).
_OWNER_KINDS: dict[str, tuple[str, str, str]] = {
    SourceType.DEVICE: ("Устройство", "devices", "Физические устройства"),
    SourceType.VM: ("ВМ", "vms", "Виртуальные машины"),
    SourceType.CONTAINER: ("Контейнер", "containers", "Контейнеры"),
}


def _source_label(source: InformationSystemSource, owners: dict[str, str], ips: Sequence[str]) -> str:
    """«ВМ «app-01»» или «Вручную: внешний шлюз» — по подписи понятно, какая строка размещения исчезнет."""
    kind = _OWNER_KINDS.get(source.source_type)
    if kind is None:
        return f"Вручную: {source.purpose or source.role or ', '.join(ips) or 'без описания'}"
    return f"{kind[0]} «{owners.get(source.owner_id or '', 'не найдено')}»"


def _describe(system: InformationSystem, session: Session) -> Sections:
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

    return Sections(delete=to_delete, detach=to_detach)


def _remove_owned(system: InformationSystem, session: Session) -> None:
    sources = session.scalars(select(InformationSystemSource).where(InformationSystemSource.information_system_id == system.id))
    for source in sources.all():
        _delete_source(source, session)  # ORM-удаление вместе с IP: массовый delete() источников запрещён (integrity.py)
    for _, model in _LINKED_TABLE_SPECS:
        session.execute(delete(model).where(model.information_system_id == system.id))


INFORMATION_SYSTEM = CascadeKind(
    resource="information-systems",
    model=InformationSystem,
    not_found="Информационная система не найдена",
    describe=_describe,
    remove_owned=_remove_owned,
    header=lambda system: {"system": {"id": system.id, "name": system.name}},
    with_it="Вместе с ней",
)
