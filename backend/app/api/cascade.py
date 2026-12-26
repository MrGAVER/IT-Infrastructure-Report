"""Предпросмотр, удаление и перенос зависимых записей для стеков, доменов VLAN, типов устройств, ВМ и контейнеров.

Устройства и ИС — в api/devices.py и api/information_systems.py; сценарий у всех общий (services/cascade_delete.py).
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from ..db import get_db
from ..schemas import WorkloadDependentsResolve
from ..services.cascade_delete import CascadeKind, preview, remove
from ..services.deletion_kinds import CONTAINER, DEVICE_TYPE, STACK, VLAN_DOMAIN, VM
from ..services.device_dependents import resolve_dependents

router = APIRouter(prefix="/api/v1", tags=["Cascade deletion"])


def _add_deletion_routes(kind: CascadeKind) -> None:
    def deletion_preview(item_id: str, session: Session = Depends(get_db)):
        """Что удалится (delete), что останется без связи (detach), что мешает (blockers). Только чтение."""
        return preview(kind, item_id, session)

    def delete_record(item_id: str, plan_token: str | None = Query(None, max_length=64), session: Session = Depends(get_db)):
        """Удаляет запись с вложенными данными. 409: есть мешающие записи или plan_token устарел."""
        return remove(kind, item_id, session, plan_token)

    slug = kind.resource.replace("-", "_")
    router.add_api_route(f"/{kind.resource}/{{item_id}}/deletion-preview", deletion_preview, methods=["GET"], name=f"{slug}_preview")
    router.add_api_route(f"/{kind.resource}/{{item_id}}", delete_record, methods=["DELETE"], name=f"{slug}_delete")


for _kind in (STACK, VLAN_DOMAIN, DEVICE_TYPE, VM, CONTAINER):
    _add_deletion_routes(_kind)


@router.post("/vms/{item_id}/dependents")
def resolve_vm_dependents(item_id: str, payload: WorkloadDependentsResolve, session: Session = Depends(get_db)):
    """Перенести контейнеры и размещения ИС этой ВМ на другую ВМ (move) или отвязать их (unbind)."""
    return resolve_dependents("vms", item_id, payload.model_dump(), session)


@router.post("/containers/{item_id}/dependents")
def resolve_container_dependents(item_id: str, payload: WorkloadDependentsResolve, session: Session = Depends(get_db)):
    """Перенести размещения ИС этого контейнера на другой контейнер (move) или отвязать их (unbind)."""
    return resolve_dependents("containers", item_id, payload.model_dump(), session)
