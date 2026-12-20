"""Ревизия реестра — счётчик фиксаций (commit) любых сессий процесса.

От неё зависят кэши производных данных (граф диаграммы, services/diagram_graph.build_graph_cached): они помнят ревизию, при которой
посчитаны, и после любой фиксации считаются устаревшими. Консервативно: сбрасывает любая фиксация, в том числе записи журнала аудита или
сессий, которые на граф не влияют, — лишний пересчёт безопаснее устаревших данных. Откат (rollback) и сессии, ничего не зафиксировавшие,
ревизию не меняют.

Отдельно отслеживается, есть ли у сессии записи, ещё не зафиксированные (``has_uncommitted_writes``): ревизия о них не знает, а граф,
построенный этой же сессией, обязан их видеть — поэтому кэши такую сессию обходят.

Инварианты:
* Слушатель висит на классе ``Session``, а не на конкретной фабрике: он видит и сессии приложения, и сессии тестов с подменённым
  ``SessionLocal``.
* Читать ревизию нужно ДО чтения данных, по которым считается кэшируемое значение. Фиксация становится видна читателям раньше, чем
  растёт счётчик, поэтому значение, посчитанное под ревизией N, содержит данные не старее N; обратное (данные старее ключа) невозможно.
* Счётчик живёт в памяти одного процесса: приложение рассчитано на один процесс (docs/known-limitations.md; при нескольких воркерах
  кэш одного не узнал бы о записи другого, и main.py предупреждает об этом при старте). Запись в БД в обход ``Session`` (Core-соединение,
  внешний процесс, восстановление файла) ревизию не меняет — такие пути кэш графа не сбрасывают."""

from __future__ import annotations

import threading

from sqlalchemy import event
from sqlalchemy.orm import Session

_lock = threading.Lock()
_revision = 0


def registry_revision() -> int:
    """Текущая ревизия реестра: растёт при каждой фиксации любой сессии процесса."""
    return _revision


_UNCOMMITTED_KEY = "registry_revision.uncommitted_writes"


def has_uncommitted_writes(session: Session) -> bool:
    """Есть ли у сессии записи (flush или INSERT/UPDATE/DELETE через ``execute``), которые ещё не зафиксированы и не откачены."""
    return bool(session.info.get(_UNCOMMITTED_KEY))


def _advance(session: Session) -> None:
    global _revision
    session.info.pop(_UNCOMMITTED_KEY, None)
    with _lock:
        _revision += 1


def _mark_flush(session: Session, _flush_context) -> None:
    session.info[_UNCOMMITTED_KEY] = True


def _mark_execute(state) -> None:
    if not state.is_select:
        state.session.info[_UNCOMMITTED_KEY] = True


def _clear_on_rollback(session: Session, previous_transaction) -> None:
    if previous_transaction.parent is None:  # откат внешней транзакции; откат SAVEPOINT оставляет внешние записи в силе
        session.info.pop(_UNCOMMITTED_KEY, None)


event.listen(Session, "after_commit", _advance)
event.listen(Session, "after_flush", _mark_flush)
event.listen(Session, "do_orm_execute", _mark_execute)
event.listen(Session, "after_soft_rollback", _clear_on_rollback)
