"""Строка предпросмотра удаления — общая часть удаления устройства (device_deletion.py) и ИС (information_system_deletion.py)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Сколько названий показывать у каждой строки предпросмотра: у коммутатора на 48 портов список имён не нужен целиком, остальное — счётчиком.
MAX_LISTED_ITEMS = 10


@dataclass
class PlanEntry:
    """Одна строка предпросмотра: что это (key, label), сколько (count) и первые названия (items)."""

    key: str
    label: str
    count: int = 0
    items: list[str] = field(default_factory=list)
    # Только у «blockers» устройства: id и название каждой записи целиком (items обрезан) — по ним окно удаления переносит или
    # отвязывает выбранные (services/device_dependents.py).
    records: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"key": self.key, "label": self.label, "count": self.count, "items": self.items[:MAX_LISTED_ITEMS]}
        if self.records:
            data["records"] = self.records
        return data


def plan_entry(key: str, label: str, names: list[str]) -> PlanEntry:
    return PlanEntry(key=key, label=label, count=len(names), items=names)


def non_empty(entries: list[PlanEntry]) -> list[dict[str, Any]]:
    """Строки для ответа API: пустые не показываются."""
    return [entry.as_dict() for entry in entries if entry.count]


def summarize(entries: list[dict[str, Any]]) -> str:
    """«порты: 12; vlan устройства: 2» — сводка удалённого для журнала аудита (пояснение в скобках отбрасывается)."""
    return "; ".join(f"{_lower_first(entry['label'].split(' (')[0])}: {entry['count']}" for entry in entries)


def _lower_first(text: str) -> str:
    """Строчная первая буква, кроме аббревиатур: «порты», но «VLAN устройства» и «установленное ПО»."""
    return text if text[1:2].isupper() else text[:1].lower() + text[1:]
