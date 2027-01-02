"""
Метаданные сущностей для конструктора отчётов.

Модели проекта (models/) описывают связи как обычные внешние ключи, без ORM-уровневых
relationship() — тот же подход уже используется в registry.py/crud/ для generic CRUD. Здесь
по тому же MODEL_MAP автоматически выводится граф связей "многие-к-одному" (по колонке с FK) и
обратных связей "один-ко-многим" (по тем же колонкам, в обратную сторону), без ручного описания
каждой пары таблиц. Связи "многие-ко-многим" (например, ИС ↔ подразделения через ISDepartment)
не требуют отдельной обработки: они выражаются как цепочка из двух связей в пути поля конструктора
(например, "information_system_departments[].department.name" — см. report_engine.py).

Полученная структура используется и для API отдачи списка полей/связей в UI конструктора, и
самим движком рендеринга (report_engine.py) для обхода путей вида "relation[].field".
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
from typing import Any

from sqlalchemy.inspection import inspect

from ..registry import DISPLAY_NAMES, MODEL_MAP
from .report_registry_rows import VIRTUAL_ENTITIES, VirtualEntity

# Поля, которые не имеет смысла показывать в конструкторе отчётов (служебные/технические).
_HIDDEN_FIELDS = {"created_at", "updated_at"}

_RU_FIELD_LABELS: dict[str, str] = {
    "id": "ID",
    "name": "Наименование",
    "description": "Описание",
    "short_name": "Краткое наименование",
    "number": "№",
    "type": "Тип",
    "purpose": "Назначение",
    "localization": "Локализация",
    "system_name": "Системное имя",
    "serial_number": "Серийный номер",
    "siem_enabled": "SIEM",
    "crypto_protection_enabled": "СКЗИ",
    "process_description": "Процесс функционирования",
    "ip_address": "IP-адрес",
    "prefix_length": "Префикс (CIDR)",
    "is_management": "Управление",
    "is_data_transfer": "Передача данных",
    "mac_address": "MAC-адрес",
    "protocol": "Протокол",
    "port": "Порт",
    "transport_protocol": "Транспортный протокол",
    "version": "Версия",
    "vendor": "Производитель",
    "model": "Модель",
    "address": "Адрес",
    "height_u": "Высота, U",
    "rack_position": "Позиция в стойке",
    "role": "Роль",
    "runtime": "Runtime",
    "runtime_version": "Версия runtime",
    "vlan_id": "VLAN ID",
    "mode": "Режим",
    "category": "Категория",
    "external_interaction": "Внешнее взаимодействие",
    "auto_sync": "Автосинхронизация",
    "action": "Действие",
    "entity_type": "Тип сущности",
    "entity_id": "ID сущности",
    "details": "Подробности",
}


def _field_label(name: str) -> str:
    return _RU_FIELD_LABELS.get(name, name)


def _table_to_resource_key() -> dict[str, str]:
    return {model.__tablename__: key for key, model in MODEL_MAP.items()}


_EXCLUDED_KEYS = frozenset({"audit-log"})  # журнал аудита в конструкторе отчётов не участвует


def _field(name: str, label: str, type_name: str, *, is_foreign_key: bool) -> dict[str, Any]:
    return {"name": name, "label": label, "type": type_name, "is_foreign_key": is_foreign_key}


def _entity(label: str, model: Any, fields: list[dict[str, Any]], to_one: dict[str, dict[str, str]]) -> dict[str, Any]:
    names = frozenset(f["name"] for f in fields)
    return {"label": label, "model": model, "fields": fields, "field_names": names, "to_one": to_one, "to_many": {}}


def _relation_name(column_name: str) -> str:
    return column_name[:-3] if column_name.endswith("_id") else f"{column_name}_ref"


def _model_entity(key: str, model: Any, table_to_key: dict[str, str]) -> dict[str, Any]:
    """Поля модели и связи «многие-к-одному» по её внешним ключам."""
    fields: list[dict[str, Any]] = []
    to_one: dict[str, dict[str, str]] = {}
    for col in inspect(model).columns:
        if col.key in _HIDDEN_FIELDS:
            continue
        fields.append(_field(col.key, _field_label(col.key), str(col.type), is_foreign_key=bool(col.foreign_keys)))
        if not col.foreign_keys:
            continue
        target = table_to_key.get(next(iter(col.foreign_keys)).column.table.name)
        if target and target not in _EXCLUDED_KEYS:
            to_one[_relation_name(col.key)] = {"target": target, "fk_column": col.key}
    return _entity(DISPLAY_NAMES.get(key, key), model, fields, to_one)


def _add_reverse_relations(meta: dict[str, dict[str, Any]]) -> None:
    """Обратные связи «один-ко-многим»: для каждой связи A.rel -> B на B регистрируется «все строки A, ссылающиеся на эту строку B».
    Если у A на B ссылается несколько колонок (Connection.source_interface_id и destination_interface_id), имя обратной связи
    включает имя связи, чтобы одна не затёрла другую."""
    target_counts = Counter((key, rel["target"]) for key, info in meta.items() for rel in info["to_one"].values())
    for key, info in meta.items():
        base_name = key.replace("-", "_")
        for rel_name, rel in info["to_one"].items():
            reverse_name = f"{base_name}_via_{rel_name}" if target_counts[key, rel["target"]] > 1 else base_name
            meta[rel["target"]]["to_many"][reverse_name] = {"source": key, "fk_column": rel["fk_column"], "via_relation": rel_name}


def _virtual_entity(entity: VirtualEntity) -> dict[str, Any]:
    """«Виртуальная» сущность report_registry_rows.py — плоские посчитанные строки регламентированного отчёта без модели БД и без
    связей: строки поставляет функция-загрузчик (ReportContext.all_rows() в report_engine.py), а не SELECT по таблице."""
    fields = [_field(f.name, f.label, "String", is_foreign_key=False) for f in entity.fields]
    return {**_entity(entity.label, None, fields, {}), "virtual_loader": entity.loader}


@lru_cache(maxsize=1)
def build_entity_metadata() -> dict[str, dict[str, Any]]:
    """Строит {entity_key: {label, model, fields:[...], field_names, to_one:{}, to_many:{}}} по MODEL_MAP.

    field_names — имена из fields: единственное, что отчёт вправе прочитать у объекта строки (report_engine._resolve).

    to_one[relation_name]  = {'target': entity_key, 'fk_column': col_name}
    to_many[relation_name] = {'source': entity_key, 'fk_column': col_name, 'via_relation': relation_name}
    """
    table_to_key = _table_to_resource_key()
    meta = {key: _model_entity(key, model, table_to_key) for key, model in MODEL_MAP.items() if key not in _EXCLUDED_KEYS}
    _add_reverse_relations(meta)
    # Виртуальные сущности — после обратных связей: у них нет ни своих to_one, ни входящих to_many.
    meta.update({entity.key: _virtual_entity(entity) for entity in VIRTUAL_ENTITIES.values()})
    return meta


def entity_metadata_public() -> list[dict[str, Any]]:
    """JSON-совместимая версия метаданных для эндпоинта /report-builder/entities (без класса модели)."""
    meta = build_entity_metadata()
    out = []
    for key, info in sorted(meta.items(), key=lambda kv: kv[1]["label"]):
        out.append(
            {
                "key": key,
                "label": info["label"],
                "fields": info["fields"],
                "to_one": [{"name": n, "target": r["target"]} for n, r in sorted(info["to_one"].items())],
                "to_many": [{"name": n, "target": r["source"]} for n, r in sorted(info["to_many"].items())],
            }
        )
    return out
