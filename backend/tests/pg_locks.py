"""Ожидание блокировок PostgreSQL в тестах на гонки."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text


def lock_waiters(observer: Any) -> int:
    """Сколько запросов этой базы сейчас ждут блокировки (observer — сессия или соединение наблюдателя).

    pg_stat_activity PostgreSQL читает один раз на транзакцию и дальше отдаёт тот же снимок. Без pg_stat_clear_snapshot() опрос,
    пришедший раньше блокировки, так и не увидел бы её, и тест падал по времени в зависимости от загрузки машины.
    """
    observer.execute(text("SELECT pg_stat_clear_snapshot()"))
    query = text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")
    return observer.execute(query).scalar_one()
