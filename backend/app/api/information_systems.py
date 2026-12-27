from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from ..db import get_db
from ..services.cascade_delete import preview, remove
from ..services.information_system_deletion import INFORMATION_SYSTEM

router = APIRouter(prefix="/api/v1/information-systems", tags=["Information systems"])


@router.get("/{item_id}/deletion-preview")
def information_system_deletion_preview(item_id: str, session: Session = Depends(get_db)):
    """Что произойдёт при удалении ИС: delete — удалится вместе с ней, detach — останется в реестре без связи с ней. Только чтение."""
    return preview(INFORMATION_SYSTEM, item_id, session)


@router.delete("/{item_id}")
def delete_information_system(item_id: str, plan_token: str | None = Query(None, max_length=64), session: Session = Depends(get_db)):
    """Удаляет ИС вместе с подразделениями-связями, протоколами, размещениями, их IP и связями со справочником размещения."""
    return remove(INFORMATION_SYSTEM, item_id, session, plan_token)
