"""Обработчики ошибок уровня БД: нарушение ссылочной целостности (409), значение не по типу колонки (422), блокировка БД (503).

Регистрируются одним вызовом ``install_error_handlers(application)`` при сборке приложения (main.create_app). Обработчик не знает о
сборке приложения, поэтому проверяется без импорта всего приложения (см. tests/test_database_busy.py).
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, OperationalError

from .services.integrity import ReferencedRecordError

logger = logging.getLogger(__name__)


async def referenced_record_handler(request: Request, exc: ReferencedRecordError) -> JSONResponse:
    """Защита уровня ORM (before_delete, см. services/integrity.py) сработала в обход
    delete_resource() — отдаём тот же 409 с тем же кодом и текстом, а не 500."""
    return JSONResponse(status_code=409, content={"detail": {"code": exc.code, "message": str(exc)}})


async def data_error_handler(request: Request, exc: DataError) -> JSONResponse:
    """Значение не подошло колонке по типу или размеру (на PostgreSQL — строка длиннее VARCHAR(n), число вне диапазона и т. п.)
    и не было поймано раньше: 422 вместо 500, текст драйвера клиенту не показывается (в нём бывают имена таблиц и
    значения). Подробности — в журнале сервера. Проверка типов и длин по метаданным модели (generic CRUD) срабатывает
    раньше и называет поле; это обработчик последней линии для остальных путей записи."""
    logger.warning("DataError при %s %s: %s", request.method, request.url.path, str(exc.orig)[:300] if exc.orig else type(exc).__name__)
    return JSONResponse(status_code=422, content={"detail": "Ошибка валидации: значение не подходит по типу или размеру."})


DATABASE_BUSY_MESSAGE = "База занята, повторите запрос."
DATABASE_BUSY_RETRY_AFTER_SECONDS = "2"


def is_database_locked(exc: OperationalError) -> bool:
    """SQLite отвечает «database is locked» («database table is locked»), когда другое соединение держит запись дольше
    busy_timeout (db.SQLITE_BUSY_TIMEOUT_MS)."""
    return "locked" in str(exc.orig).lower()


async def operational_error_handler(request: Request, exc: OperationalError) -> JSONResponse:
    """Блокировка БД при параллельных записях — временная ситуация: 503 с Retry-After вместо 500, текст драйвера клиенту не
    показывается. Любая другая операционная ошибка (БД недоступна, обрыв соединения) поднимается как есть: это сбой
    сервера, а не просьба повторить."""
    if not is_database_locked(exc):
        raise exc
    logger.warning("База данных занята при %s %s: %s", request.method, request.url.path, str(exc.orig)[:200])
    return JSONResponse(
        status_code=503,
        content={"detail": DATABASE_BUSY_MESSAGE},
        headers={"Retry-After": DATABASE_BUSY_RETRY_AFTER_SECONDS},
    )


def install_error_handlers(application: FastAPI) -> None:
    """Подключает обработчики ошибок БД к приложению (обработчик 422 при разборе запроса и формат OpenAPI ставит сама сборка)."""
    application.add_exception_handler(ReferencedRecordError, referenced_record_handler)
    application.add_exception_handler(DataError, data_error_handler)
    application.add_exception_handler(OperationalError, operational_error_handler)
