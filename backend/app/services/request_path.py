"""Путь запроса в том виде, в каком его видит маршрутизатор. Все проверки по пути в middleware берут его только отсюда.

За префиксом (``uvicorn --root-path /infra``, ``UVICORN_ROOT_PATH``) в ``scope["path"]`` лежит ``/infra/api/v1/…``, а маршрутизатор
Starlette префикс вычитает. Слой, сравнивающий сырой путь с ``/api/``, пропускал бы запрос, который обработчик всё равно получит.

Функция Starlette приватная, но своя копия её правил могла бы разойтись с маршрутизатором — а это и есть обход проверок. Если
Starlette переименует функцию, приложение не запустится, вместо того чтобы молча остаться без защиты.

Пример: ``route_path({"path": "/infra/api/v1/health", "root_path": "/infra"})  # → "/api/v1/health"``
"""

from __future__ import annotations

from starlette._utils import get_route_path
from starlette.types import ASGIApp, Receive, Scope, Send

# Первые сегменты путей самого приложения: префикс с таким же началом нельзя отличить от них, поэтому повтор у него не убирается.
RESERVED_PREFIX_SEGMENTS = frozenset({"api", "assets", "docs", "redoc", "openapi.json"})


def route_path(scope: Scope) -> str:
    """Путь без ``root_path``; пустая строка, если запрошен сам префикс."""
    return get_route_path(scope)


def public_prefix(scope: Scope) -> str:
    """Префикс публикации для ссылок и cookie: "" или "/infra". Ведущая косая черта одна, поэтому «//чужой-хост» не получится."""
    trimmed = str(scope.get("root_path", "")).strip("/")
    return f"/{trimmed}" if trimmed else ""


class RepeatedPrefixMiddleware:
    """Под префиксом приложение открывается и напрямую, минуя прокси, и за прокси, который префикс не срезает.

    uvicorn приклеивает root_path к любому пути. Если клиент уже прислал префикс (браузер открыл http://сервер:8000/infra/),
    выходит /infra/infra/…, и вместо файлов интерфейса отдавалась страница — пустой экран. Повтор убирается здесь, в самом внешнем
    слое: все проверки и маршрутизатор видят один и тот же путь."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            prefix = public_prefix(scope)
            if prefix and prefix.split("/")[1] not in RESERVED_PREFIX_SEGMENTS:
                path = route_path(scope)
                if path.startswith(f"{prefix}/"):
                    scope["path"] = scope["root_path"] + path[len(prefix) :]
        await self.app(scope, receive, send)
