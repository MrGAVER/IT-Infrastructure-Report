"""Сжатие JSON-ответов API (gzip) — только чтение под /api/v1/, без путей с учётными данными и без файлов.

Списки реестра на тысячах устройств — мегабайты JSON (1,3 МБ на 2000 устройств), и по сети их разумно сжимать: JSON сжимается в
десять и более раз. Сжатие включает не всё подряд:

* только GET: тело запроса и ответы на запись сжимать нечего, а смешивать ввод клиента с секретом в сжатом ответе — условие атаки BREACH;
* только /api/v1/ и не /api/v1/auth/: ответы учётных записей и сессий не сжимаются по той же причине;
* не скачивание отчётов и не экспорт диаграмм: это файлы (xlsx/docx/vsdx уже сжаты, svg/drawio отдаются вложением);
* не статика интерфейса (/assets, /): её отдаёт StaticFiles, а за сжатием статики следит обратный прокси.

Заголовок Cache-Control: no-store на ответы API ставит SecurityHeadersMiddleware независимо от сжатия; ETag намеренно не добавляется:
он имеет смысл только для кэша браузера, а реестр не должен оседать в кэше (см. services/auth/security_headers.py)."""

from __future__ import annotations

from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from .request_path import route_path

API_PREFIX = "/api/v1/"
# Сегменты пути, при которых ответ сжимать нельзя или незачем (см. докстринг модуля).
_EXCLUDED_PREFIXES = ("/api/v1/auth/",)
_EXCLUDED_MARKERS = ("/download/", "/export")


def is_compressible_path(path: str) -> bool:
    """Относится ли путь к JSON-чтению API, которое имеет смысл сжимать."""
    if not path.startswith(API_PREFIX) or path.startswith(_EXCLUDED_PREFIXES):
        return False
    return not any(marker in path for marker in _EXCLUDED_MARKERS)


class SelectiveGZipMiddleware:
    """gzip для GET-ответов на путях из is_compressible_path; остальные запросы проходят мимо без изменений. Чистый ASGI, как все слои
    над обработчиком (services/body_limit.py): тело запроса не читается и не оборачивается."""

    def __init__(self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 5) -> None:
        self.app = app
        self._gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "GET" and is_compressible_path(route_path(scope)):
            await self._gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)
