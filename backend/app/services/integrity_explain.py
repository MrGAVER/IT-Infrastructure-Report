"""Расшифровка нарушения ограничения БД в сообщение, по которому пользователь понимает, что исправить.

Раньше на любое нарушение клиент получал «Нарушение целостности данных: операция противоречит существующим записям» — не видно ни
раздела, ни поля, ни того, с чем конфликт. Здесь из ошибки драйвера (SQLite и PostgreSQL) берутся только вид нарушения, таблица и
колонки, а клиенту отдаётся русский текст: раздел, подписи полей, значения из его же запроса и найденная конфликтующая запись.
Имена таблиц, ограничений и текст драйвера в ответ не попадают (тесты test_code_review_correctness.py): они остаются в логе сервера.

Виды: unique — такая запись уже есть; not_null — не заполнено обязательное поле; foreign_key — указана несуществующая связанная запись
либо запись используется другими; check — значение не проходит проверку. Любая ошибка разбора или поиска не мешает ответу:
explain_integrity_error() тогда возвращает None, а вызывающий отдаёт прежнее общее сообщение.
Пример: explain_integrity_error("vlans", exc, data={"vlan_id": 30, "domain_id": "..."}, session=session).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import Session

from ..registry import DISPLAY_NAMES, MODEL_MAP

logger = logging.getLogger(__name__)

# SQLSTATE PostgreSQL → вид нарушения.
_SQLSTATE_KINDS = {"23505": "unique", "23502": "not_null", "23503": "foreign_key", "23514": "check"}
_MAX_VALUE_LENGTH = 60
_MAX_SUMMARY_FIELDS = 4
# Поля, по которым запись узнают в списке: идут первыми в описании существующей записи и в названии связанной.
_IDENTITY_FIELDS = ("name", "system_name", "serial_number", "vlan_id", "number", "title", "username", "ip_address", "model")
# Подписи, которых нет среди подписей конструктора отчётов (services/report_meta.py): в основном поля-ссылки.
_EXTRA_LABELS = {
    "domain_id": "Домен VLAN",
    "device_type_id": "Тип устройства",
    "manufacturer_id": "Производитель",
    "category_id": "Категория",
    "physical_device_id": "Физическое устройство",
    "virtual_machine_id": "Виртуальная машина",
    "container_id": "Контейнер",
    "building_id": "Здание",
    "room_id": "Помещение",
    "rack_id": "Стойка",
    "information_system_id": "Информационная система",
    "interface_id": "Порт",
    "parent_interface_id": "Порт",
    "source_interface_id": "Порт источника",
    "destination_interface_id": "Порт назначения",
    "operating_system_id": "Операционная система",
    "embedded_os_id": "Встроенная ОС",
    "stack_id": "Стек",
    "group_id": "Группа портов",
    "software_asset_id": "Программный актив",
    "protocol_catalog_id": "Протокол и порт",
    "connection_type_id": "Тип подключения",
    "source_device_id": "Устройство-источник",
    "owner_id": "Владелец",
    "owner_type": "Тип владельца",
    "source_type": "Тип источника",
    "position": "Позиция",
    "sort_order": "Порядок",
    "username": "Имя пользователя",
    "email": "Эл. почта",
}


@dataclass(frozen=True)
class Violation:
    """Что нарушено: вид, таблица, колонки и (для ссылок) таблица, на которую ссылаются или которая ссылается."""

    kind: str  # unique | not_null | foreign_key | check | other
    table: str | None = None
    columns: tuple[str, ...] = ()
    other_table: str | None = None
    still_referenced: bool = False  # PostgreSQL: «запись всё ещё используется» (удаление родителя), а не «родителя нет»


_SQLITE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("unique", r"unique constraint failed: (?P<cols>.+)"),
    ("not_null", r"not null constraint failed: (?P<cols>.+)"),
    ("foreign_key", r"foreign key constraint failed"),
    ("check", r"check constraint failed"),
)


def _split_qualified(cols: str) -> tuple[str | None, tuple[str, ...]]:
    """«vlans.domain_id, vlans.vlan_id» → («vlans», («domain_id», «vlan_id»))."""
    parts = [part.strip() for part in cols.split(",") if part.strip()]
    table = parts[0].split(".")[0] if parts and "." in parts[0] else None
    return table, tuple(part.split(".")[-1] for part in parts)


def _key_columns(detail: str) -> tuple[str, ...]:
    """«Key (domain_id, vlan_id)=(…) already exists.» → («domain_id», «vlan_id»); выражения вроде lower(name) отсеиваются позже."""
    match = re.search(r"Key \((?P<cols>.+?)\)=\(", detail)
    return tuple(part.strip() for part in match.group("cols").split(",")) if match else ()


def _from_postgres(orig: Any) -> Violation | None:
    state = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    kind = _SQLSTATE_KINDS.get(str(state)) if state else None
    if kind is None:
        return None
    diag = getattr(orig, "diag", None)
    detail = getattr(diag, "message_detail", None) or ""
    column = getattr(diag, "column_name", None)
    columns = (column,) if kind == "not_null" and column else _key_columns(detail)
    other = re.search(r'table "(?P<table>\w+)"', detail)
    return Violation(
        kind,
        table=getattr(diag, "table_name", None),
        columns=columns,
        other_table=other.group("table") if other else None,
        still_referenced="is still referenced" in detail,
    )


def parse_violation(exc: IntegrityError) -> Violation:
    """Вид нарушения и его колонки из ошибки драйвера; Violation('other') — если распознать не удалось."""
    orig = exc.orig
    postgres = _from_postgres(orig)
    if postgres is not None:
        return postgres
    text = str(orig).lower()
    for kind, pattern in _SQLITE_PATTERNS:
        match = re.search(pattern, text)
        if match:
            table, columns = _split_qualified(match.groupdict().get("cols", ""))
            return Violation(kind, table=table, columns=columns)
    if "duplicate key value violates unique constraint" in text:
        return Violation("unique")
    return Violation("other")


def _models_by_table() -> dict[str, tuple[str, Any]]:
    return {model.__tablename__: (key, model) for key, model in MODEL_MAP.items()}


def _section(key: str | None) -> str:
    return DISPLAY_NAMES.get(key or "", key or "записи")


def _label(column: str) -> str:
    from .report_meta import _RU_FIELD_LABELS  # отложенный импорт: report_meta тянет реестр отчётов, а здесь он нужен только при ошибке

    return _EXTRA_LABELS.get(column) or _RU_FIELD_LABELS.get(column, column)


def _column_names(model: Any) -> set[str]:
    return {column.key for column in inspect(model).columns}


def _parent_model(model: Any, column: str) -> Any | None:
    """Модель, на которую ссылается колонка-внешний ключ (None — колонка не ссылка или родитель вне реестра)."""
    foreign_keys = list(inspect(model).columns[column].foreign_keys)
    entry = _models_by_table().get(foreign_keys[0].column.table.name) if foreign_keys else None
    return entry[1] if entry else None


def _record_name(obj: Any) -> str:
    for field in _IDENTITY_FIELDS:
        value = getattr(obj, field, None)
        if value not in (None, ""):
            return str(value)
    return "без названия"


def _shorten(text: str) -> str:
    return text if len(text) <= _MAX_VALUE_LENGTH else text[: _MAX_VALUE_LENGTH - 1] + "…"


def _display(model: Any, column: str, value: Any, session: Session | None) -> str:
    """Значение для сообщения: у ссылки — название связанной записи (UUID пользователю ничего не говорит)."""
    if value is None or value == "":
        return "—"
    parent = _parent_model(model, column)
    if parent is not None and session is not None:
        found = session.get(parent, value)
        return f"«{_shorten(_record_name(found))}»" if found is not None else "«запись не найдена»"
    if isinstance(value, bool):
        return "да" if value else "нет"
    return f"«{_shorten(value)}»" if isinstance(value, str) else _shorten(str(value))


def _find_existing(model: Any, columns: list[str], data: dict[str, Any] | None, session: Session | None, item_id: str | None) -> Any | None:
    """Запись, с которой конфликтует сохраняемая: те же значения всех колонок ограничения (кроме самой сохраняемой записи)."""
    if session is None or not data or any(data.get(column) in (None, "") for column in columns):
        return None
    stmt = select(model).where(*(getattr(model, column) == data[column] for column in columns))
    if item_id:
        stmt = stmt.where(model.id != item_id)
    return session.scalars(stmt.limit(1)).first()


def _summary(model: Any, obj: Any, columns: list[str], session: Session | None) -> str:
    """«VLAN ID: 30, Наименование: первый, Домен VLAN: «Домен 1»» — по чему найти конфликтующую запись."""
    available = _column_names(model)
    fields = list(dict.fromkeys([*columns, *(f for f in _IDENTITY_FIELDS if f in available)]))[:_MAX_SUMMARY_FIELDS]
    return ", ".join(f"{_label(field)}: {_display(model, field, getattr(obj, field, None), session)}" for field in fields)


def _explain_unique(section: str, model: Any, columns: list[str], data: dict | None, session: Session | None, item_id: str | None) -> str:
    lines = [f"Не удалось сохранить в разделе «{section}»: такая запись уже существует."]
    if columns:
        shown = [
            f"«{_label(c)}» = {_display(model, c, data[c], session)}" if data and data.get(c) not in (None, "") else f"«{_label(c)}»"
            for c in columns
        ]
        lines.append("Совпадают поля: " + "; ".join(shown) + ".")
        existing = _find_existing(model, columns, data, session, item_id)
        if existing is not None:
            lines.append(f"Уже существует: {_summary(model, existing, columns, session)}.")
    lines.append("Измените совпадающие значения или отредактируйте существующую запись.")
    return "\n".join(lines)


def _missing_parents(model: Any, data: dict[str, Any] | None, session: Session | None) -> list[str]:
    """Подписи полей-ссылок из запроса, на которые в базе нет записи (удалена, пока форма была открыта)."""
    if model is None or not data or session is None:
        return []
    missing = []
    for column in _column_names(model):
        parent = _parent_model(model, column)
        if parent is not None and data.get(column) not in (None, "") and session.get(parent, data[column]) is None:
            missing.append(f"«{_label(column)}»")
    return missing


def _explain_foreign_key(v: Violation, section: str, model: Any, data: dict | None, session: Session | None, deleting: bool) -> str:
    if deleting or v.still_referenced:
        where = f" (например, в разделе «{_section(_models_by_table().get(v.other_table or '', (None,))[0])}»)" if v.other_table else ""
        return f"Запись используется другими записями{where} и не может быть удалена. Сначала уберите её оттуда."
    missing = _missing_parents(model, data, session)
    if missing:
        return (
            f"Не удалось сохранить в разделе «{section}»: выбранная связанная запись не существует — {', '.join(missing)}. "
            "Возможно, её только что удалили. Обновите данные и выберите значение заново."
        )
    return (
        f"Не удалось сохранить в разделе «{section}»: нарушена связь с другими записями — выбранная запись не существует либо используется "
        "другими записями. Обновите данные и повторите."
    )


def explain_integrity_error(
    resource: str,
    exc: IntegrityError,
    data: dict[str, Any] | None = None,
    session: Session | None = None,
    item_id: str | None = None,
    deleting: bool = False,
) -> str | None:
    """Русское сообщение о нарушении ограничения или None, если вид нарушения не распознан (вызывающий отдаёт общее сообщение)."""
    violation = parse_violation(exc)
    if violation.kind == "other":
        return None
    entry = _models_by_table().get(violation.table or "")
    key, model = entry if entry else (resource, MODEL_MAP.get(resource))
    section = _section(key)
    known = _column_names(model) if model is not None else set()
    columns = [column for column in violation.columns if column in known]
    if violation.kind == "unique":
        return _explain_unique(section, model, columns, data, session, item_id)
    if violation.kind == "not_null":
        field = f" «{_label(columns[0])}»" if columns else ""
        return f"Не заполнено обязательное поле{field} (раздел «{section}»). Заполните его и повторите."
    if violation.kind == "foreign_key":
        return _explain_foreign_key(violation, section, model, data, session, deleting)
    return f"Значение не проходит проверку ограничений в разделе «{section}». Проверьте введённые данные."
