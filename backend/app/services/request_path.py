"""Путь запроса в том виде, в каком его видит маршрутизатор. Все проверки по пути в middleware берут его только отсюда.

За префиксом (``uvicorn --root-path /infra``, ``UVICORN_ROOT_PATH``) в ``scope["path"]`` лежит ``/infra/api/v1/…``, а маршрутизатор
Starlette префикс вычитает. Слой, сравнивающий сырой путь с ``/api/``, пропускал бы запрос, который обработчик всё равно получит.

Функция Starlette приватная, но своя копия её правил могла бы разойтись с маршрутизатором — а это и есть обход проверок. Если
Starlette переименует функцию, приложение не запустится, вместо того чтобы молча остаться без защиты.

Пример: ``route_path({"path": "/infra/api/v1/health", "root_path": "/infra"})  # → "/api/v1/health"``
"""

from __future__ import annotations

from starlette._utils import get_route_path
from starlette.types import Scope


def route_path(scope: Scope) -> str:
    """Путь без ``root_path``; пустая строка, если запрошен сам префикс."""
    return get_route_path(scope)


def public_prefix(scope: Scope) -> str:
    """Префикс публикации для ссылок и cookie: "" или "/infra". Ведущая косая черта одна, поэтому «//чужой-хост» не получится."""
    trimmed = str(scope.get("root_path", "")).strip("/")
    return f"/{trimmed}" if trimmed else ""
