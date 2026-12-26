from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from ..db import get_db
from ..services.information_system_deletion import build_information_system_deletion_plan, delete_information_system_cascade

router = APIRouter(prefix="/api/v1/information-systems", tags=["Information systems"])


@router.get("/{item_id}/deletion-preview")
def information_system_deletion_preview(item_id: str, session: Session = Depends(get_db)):
    """Что произойдёт при удалении ИС: delete — удалится вместе с ней, detach — останется в реестре без связи с ней. Только чтение."""
    return build_information_system_deletion_plan(item_id, session)


@router.delete("/{item_id}")
def delete_information_system(item_id: str, plan_token: str | None = Query(None, max_length=64), session: Session = Depends(get_db)):
    """Удаляет ИС вместе с подразделениями-связями, протоколами, размещениями, их IP и связями со справочником размещения."""
    return delete_information_system_cascade(item_id, session, plan_token)
