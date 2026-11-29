"""Модель результата проверок согласованности: находка, её важность и категория.

Находка описывает одно место в реестре, где данные противоречат друг другу (`consistency`) или не заполнены настолько, что
отчёт по листу будет неполным (`completeness`). Проверки только читают БД и ничего не исправляют: решение, какая из двух
версий данных верна, принимает человек.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class Category(StrEnum):
    CONSISTENCY = "consistency"
    COMPLETENESS = "completeness"


SEVERITY_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}

# Листы отчёта, к которым относятся проверки полноты: 1 — перечень ИС, 2 — физические устройства, 3 — подключения, 4 — ВМ.
SHEETS = (1, 2, 3, 4)


def ref(entity_type: str, entity_id: str | None) -> dict[str, str | None]:
    """Ссылка на объект реестра для `Finding.identity`: `_identity` сводит такой словарь к паре (тип, id), так что переименование объекта
    отпечаток не меняет."""
    return {"entity_type": entity_type, "entity_id": entity_id}


def _identity(value: Any) -> Any:
    """Часть `details`, определяющая, ТА ЖЕ это проблема или уже другая: объекты сводятся к паре (тип, id) — переименование
    устройства или порта проблему не меняет, а появление ещё одного владельца адреса — меняет; списки сравниваются как наборы."""
    if isinstance(value, dict):
        if "entity_id" in value:
            return [value.get("entity_type"), value["entity_id"]]
        return {key: _identity(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return sorted((_identity(item) for item in value), key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
    return value


@dataclass(frozen=True, slots=True)
class Finding:
    """Одна находка. `entity_type`/`entity_id` указывают на объект реестра, к которому ведёт ссылка в интерфейсе."""

    rule: str
    severity: Severity
    category: Category
    entity_type: str
    entity_id: str
    entity_name: str
    message: str
    sheet: int | None = None
    details: dict[str, Any] = field(default_factory=dict)
    # Суть дефекта для отпечатка: только машинные коды и ссылки на объекты (`ref`), без строк для показа и счётчиков. None — суть берётся из
    # `details`, как раньше. Нужно, когда в `details` попадает отображаемый текст (названия зданий, русские подписи полей) или число,
    # изменение которых проблему не меняет. На JSON ответа API не влияет.
    identity: dict[str, Any] | None = None

    def _fingerprint_of(self, essence: Any) -> str:
        basis = [self.rule, self.entity_type, self.entity_id, _identity(essence)]
        return hashlib.sha256(json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @property
    def fingerprint(self) -> str:
        """Отпечаток состояния проблемы (sha256, 64 hex-символа): правило, объект и суть дефекта. Одобрение привязано к нему, поэтому
        теряет силу, когда проблема меняется (другой набор владельцев адреса, другое недостающее поле), и не зависит от текста
        сообщения и названий объектов — формулировку можно править, а здание переименовывать без потери одобрений. Суть — `identity`
        (а если он не задан, `details`)."""
        return self._fingerprint_of(self.identity if self.identity is not None else self.details)

    @property
    def legacy_fingerprint(self) -> str:
        """Отпечаток по прежней формуле (суть — всегда `details`, включая показанный текст и счётчики): по нему узнаются одобрения, выданные
        до введения `identity` (см. approvals.rekey_legacy_approvals). У находки без `identity` совпадает с `fingerprint`."""
        return self._fingerprint_of(self.details)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "rule": self.rule,
            "severity": self.severity.value,
            "category": self.category.value,
            "sheet": self.sheet,
            "entity_type": self.entity_type,
            "entity_id": self.entity_id,
            "entity_name": self.entity_name,
            "message": self.message,
            "details": self.details,
        }
