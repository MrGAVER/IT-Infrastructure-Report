"""Использование записей справочников: число по каждой записи и список использующих объектов (экран «Другие справочники»).

Только чтение; расчёт — в services/catalog_usage.py.
"""

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from ..db import get_db
from ..registry import MODEL_MAP
from ..services.catalog_usage import CATALOG_REFS, usage_counts, usage_records

router = APIRouter(prefix="/api/v1/catalog-usage", tags=["Catalog usage"])


class CatalogUsageCounts(BaseModel):
    counts: dict[str, int]


class CatalogUsageRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: str
    kind_label: str
    id: str
    name: str
    target_type: str | None
    target_id: str | None
    target_port_id: str | None
    target_subinterface_ids: list[str]


class CatalogUsageList(BaseModel):
    items: list[CatalogUsageRecord]


def _ensure_catalog(resource: str) -> None:
    if resource not in CATALOG_REFS:
        raise HTTPException(404, "Использование для этого справочника не считается")


@router.get("/{resource}", response_model=CatalogUsageCounts)
def catalog_usage_counts(resource: str, session: Session = Depends(get_db)):
    """Сколько объектов использует каждую запись справочника. Записей без использований в ответе нет."""
    _ensure_catalog(resource)
    return {"counts": usage_counts(session, resource)}


@router.get("/{resource}/{item_id}", response_model=CatalogUsageList)
def catalog_usage_list(resource: str, item_id: str = Path(max_length=36), session: Session = Depends(get_db)):
    """Объекты, использующие запись справочника."""
    _ensure_catalog(resource)
    if session.get(MODEL_MAP[resource], item_id) is None:
        raise HTTPException(404, "Запись не найдена")
    return {"items": usage_records(session, resource, item_id)}
