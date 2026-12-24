"""Generic CRUD: список с фильтрами и пагинацией, создание и изменение записей любого ресурса.

Модуль не знает о конкретных моделях: всё особое (порядок строк, обогащение, проверки, побочные действия) берётся из
реестра хуков — см. crud/hooks.py. Новый ресурс с особым поведением правит только реестр, а не этот файл.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from fastapi import HTTPException
from sqlalchemy import Select, String, func, or_, select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import Session
from ...constants import AuditAction, ErrorCode
from ..integrity import integrity_error_response
from .audit_log import _describe_update, audit, describe_record
from .columns import allowed_columns, model_for
from ..timeutil import to_naive_utc
from .hooks import hooks_for
from .payload import ensure_writable, validate_column_types, validate_payload_schema
from .validators import _release_rack_slot, validate_resource
from ..db_locks import lock_for_write


def _parse_range_datetime(value: str, *, end_of_day: bool) -> datetime:
    """Парсит date_from/date_to для list_resource(). Принимает как чистую дату
    (input[type=date] с фронтенда, 'YYYY-MM-DD'), так и полный ISO datetime.
    Чистая дата в end_of_day-позиции трактуется как конец дня (включительно),
    иначе фильтр 'по 15.08.2026' исключал бы записи, сделанные в течение этого дня."""
    text = value
    if end_of_day and "T" not in value:
        text = f"{value}T23:59:59.999999"
    try:
        # В БД время хранится как naive UTC, а API отдаёт его с «+00:00» (services/timeutil.py): значение со смещением,
        # присланное клиентом обратно (например, created_at записи как граница периода), приводится к UTC без tzinfo —
        # иначе сравнение с колонкой шло бы по тексту со смещением. Чистая дата и время без смещения — как раньше.
        return to_naive_utc(datetime.fromisoformat(text))
    except (ValueError, OverflowError) as exc:
        # OverflowError — не подкласс ValueError: приведение крайней даты со смещением к UTC («0001-01-01T00:00:00+14:00»,
        # «9999-12-31T23:59:59-14:00») выходит за пределы datetime и раньше отвечало 500.
        raise HTTPException(422, f"Некорректная дата: {value}") from exc


def _apply_ordering(stmt: Select[Any], model: Any) -> Select[Any]:
    return stmt.order_by(*hooks_for(model).ordering(model))


def _apply_search(stmt: Select[Any], model: Any, q: str | None) -> Select[Any]:
    """Поиск q: подстрока без учёта регистра по всем текстовым колонкам модели."""
    if not q:
        return stmt
    text_cols = [c for c in inspect(model).columns if isinstance(c.type, String)]  # Text — подкласс String
    if not text_cols:
        return stmt
    return stmt.where(
        or_(*[func.lower(c).contains(q.lower(), autoescape=True) for c in text_cols])
    )  # autoescape: «%» и «_» из поиска — обычные символы, а не шаблон LIKE


_TRUE_TEXTS = frozenset({"1", "true", "yes"})
_FALSE_TEXTS = frozenset({"0", "false", "no"})


def _coerce_filter_value(col: Any, value: str) -> Any:
    """Приводит строку из query-параметра к python-типу колонки (bool, int); остальные типы — как есть.

    Без приведения значение уходит в запрос строкой: на PostgreSQL сравнение boolean/integer с varchar — ошибка (500),
    а на SQLite «flag = 'true'» молча ничего не находит. Непригодное значение — 422 с именем поля, а не ошибка SQL."""
    try:
        python_type = col.type.python_type
    except NotImplementedError:  # тип без python_type (например, JSON): сравниваем как есть
        return value
    text = value.strip().lower()
    if python_type is bool:
        if text in _TRUE_TEXTS:
            return True
        if text in _FALSE_TEXTS:
            return False
        raise HTTPException(422, f"Поле {col.key}: ожидается true или false, получено {value!r}")
    if python_type is int:
        try:
            return int(text)
        except ValueError:
            raise HTTPException(422, f"Поле {col.key}: ожидается целое число, получено {value!r}") from None
    return value


def _apply_filters(stmt: Select[Any], model: Any, filters: dict[str, str] | None) -> Select[Any]:
    """Фильтры «поле = значение» (значение приводится к типу колонки); пустое значение означает IS NULL; неизвестное поле — 422."""
    if not filters:
        return stmt
    column_names = {c.key for c in inspect(model).columns}
    for key, value in filters.items():
        if key not in column_names:
            raise HTTPException(422, f"Неизвестное поле фильтра: {key}")
        col = getattr(model, key)
        stmt = stmt.where(col.is_(None)) if value == "" else stmt.where(col == _coerce_filter_value(col, value))
    return stmt


def _apply_date_range(stmt: Select[Any], model: Any, date_from: str | None, date_to: str | None) -> Select[Any]:
    if date_from:
        stmt = stmt.where(model.created_at >= _parse_range_datetime(date_from, end_of_day=False))
    if date_to:
        stmt = stmt.where(model.created_at <= _parse_range_datetime(date_to, end_of_day=True))
    return stmt


def _enrich_rows(model: Any, rows: Any, session: Session) -> Any:
    return hooks_for(model).enrich_rows(rows, session)


def list_resource(
    resource: str,
    session: Session,
    q: str | None = None,
    offset: int = 0,
    limit: int = 100,
    filters: dict[str, str] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    with_total: bool = True,
) -> dict[str, Any]:
    """Страница записей ресурса. `total` — число всех записей, подходящих под фильтры: нужен интерфейсу для пагинации.

    with_total=False пропускает COUNT(*) (`total` — None) для читателя, который идёт по страницам до конца и сам определяет конец по
    неполной странице (экспорт журнала аудита, services/audit_export.py): иначе каждая из страниц заново считала бы весь
    отфильтрованный набор."""
    model = model_for(resource)
    stmt = _apply_search(select(model), model, q)
    stmt = _apply_filters(stmt, model, filters)
    stmt = _apply_date_range(stmt, model, date_from, date_to)
    # Сортировка — только для страницы: в подзапросе подсчёта ORDER BY лишняя работа (особенно на PostgreSQL).
    total = (session.scalar(select(func.count()).select_from(stmt.subquery())) or 0) if with_total else None
    rows = session.scalars(_apply_ordering(stmt, model).offset(offset).limit(limit)).all()
    return {"items": _enrich_rows(model, rows, session), "total": total, "offset": offset, "limit": limit}


@contextmanager
def _translated_write_errors(resource: str, session: Session, data: dict | None = None, item_id: str | None = None) -> Iterator[None]:
    """Откат транзакции и перевод ошибок БД при записи: нарушение ограничения → понятный ответ, неподходящее значение → 422.

    data — сохраняемая запись целиком (при правке: с применёнными изменениями), item_id — её id при правке: по ним сообщение о
    нарушении называет поля и конфликтующую запись (services/integrity_explain.py)."""
    try:
        yield
    except IntegrityError as exc:
        session.rollback()
        raise integrity_error_response(resource, exc, data=data, session=session, item_id=item_id) from exc
    except DataError:
        # Значение не подошло колонке (тип/размер) уже в БД: откатываем явно, а не полагаясь на закрытие сессии, и отдаём
        # дальше — main.data_error_handler ответит 422 без текста драйвера.
        session.rollback()
        raise


def create_resource(resource: str, payload: dict[str, Any], session: Session) -> dict[str, Any]:
    ensure_writable(resource)
    payload = validate_payload_schema(resource, payload, is_update=False)
    model = model_for(resource)
    allowed = allowed_columns(model)
    hooks = hooks_for(model)
    data = {k: v for k, v in payload.items() if k in allowed}
    validate_column_types(model, data)
    lock_for_write(session)
    hooks.prepare(data, session)
    hooks.validate_create(data, session)
    validate_resource(
        model,
        data,
        session,
        confirm_duplicate=bool(payload.get("confirm_system_name_duplicate")),
        confirm_rack_reassign=bool(payload.get("confirm_rack_position_reassign")),
    )
    _release_rack_slot(model, data, session)
    obj = model(**data)
    session.add(obj)
    with _translated_write_errors(resource, session, data=data):
        session.flush()
        hooks.after_create(obj, session)
        audit(session, resource, str(obj.id), AuditAction.CREATE, f"Создание записи: {describe_record(obj)}")
        session.commit()
        return hooks.to_dict(obj, session)


_STALE_RECORD_MESSAGE = "Запись изменена другим пользователем. Обновите форму и повторите правку."


def _to_millis(value: datetime) -> datetime:
    """Время с точностью до миллисекунды: JavaScript (Date.toISOString) микросекунды отбрасывает, и клиент, пересобравший строку,
    иначе получал бы ложный конфликт на собственной непротиворечивой записи."""
    return value.replace(microsecond=value.microsecond // 1000 * 1000)


def _assert_not_stale(obj: Any, expected: Any) -> None:
    """Оптимистичная блокировка: если клиент прислал expected_updated_at — значение updated_at записи, которое он
    получил при чтении, — а в БД оно уже другое, запись изменил кто-то ещё и тихо затирать его правку нельзя: 409 STALE_RECORD.

    Поле необязательное: без него (старый клиент, скрипт, импорт) поведение прежнее — выигрывает последняя запись. Модель без
    отметки updated_at сверять не с чем, её проверка пропускается. Значение не строка или не дата — 422, а не молчаливый пропуск:
    клиент, который проверку просил, должен узнать, что она не сработала."""
    if expected is None:
        return
    current = getattr(obj, "updated_at", None)
    if current is None:
        return
    if not isinstance(expected, str):
        raise HTTPException(422, "expected_updated_at: ожидается строка с датой и временем ISO 8601")
    if _to_millis(_parse_range_datetime(expected, end_of_day=False)) != _to_millis(current):
        raise HTTPException(409, {"code": ErrorCode.STALE_RECORD, "message": _STALE_RECORD_MESSAGE})


def update_resource(resource: str, item_id: str, payload: dict[str, Any], session: Session) -> dict[str, Any]:
    ensure_writable(resource)
    payload = validate_payload_schema(resource, payload, is_update=True)
    model = model_for(resource)
    hooks = hooks_for(model)
    # Два PUT с одним expected_updated_at должны выстроиться в очередь, иначе оба пройдут проверку по старому снимку и правка первого
    # молча пропадёт. PostgreSQL — FOR UPDATE строки; SQLite FOR UPDATE не знает — блокировка записи базы до чтения (db_locks).
    lock_for_write(session)
    obj = session.get(model, item_id, with_for_update=True)
    if obj is None:
        raise HTTPException(404, "Запись не найдена")
    _assert_not_stale(obj, payload.get("expected_updated_at"))
    allowed = allowed_columns(model)
    before = {k: getattr(obj, k) for k in allowed}
    changes = {k: v for k, v in payload.items() if k in allowed}
    validate_column_types(model, changes)
    proposed = dict(before)
    proposed.update(changes)
    hooks.prepare(proposed, session)
    hooks.validate_update(proposed, before, session, item_id)
    validate_resource(
        model,
        proposed,
        session,
        item_id,
        bool(payload.get("confirm_system_name_duplicate")),
        bool(payload.get("confirm_rack_position_reassign")),
    )
    _release_rack_slot(model, proposed, session, item_id)
    # Присланное клиентом плюс всё, что изменил hooks.prepare (вычисляемые поля): записывается ровно то, что прошло проверки.
    for key in allowed:
        if key in changes or proposed[key] != before[key]:
            setattr(obj, key, proposed[key])
    with _translated_write_errors(resource, session, data=proposed, item_id=item_id):
        session.flush()
        notes = hooks.after_update(obj, payload, before, session)
        audit(session, resource, str(obj.id), AuditAction.UPDATE, _describe_update(before, proposed))
        for note in notes:
            audit(session, resource, str(obj.id), AuditAction.UPDATE, note)
        session.commit()
        return hooks.to_dict(obj, session)
