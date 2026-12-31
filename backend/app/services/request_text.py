"""Чистка JSON-тела запроса к /api/* от символов, недопустимых в XML, — до проверок и обработчика.

Именно здесь, а не при записи в БД: проверка дубликата имени, ``min_length`` и журнал аудита должны видеть то значение, которое
будет сохранено. Иначе «core\\x0bsw» прошёл бы проверку и стал вторым «core sw», а строка из одного ``\\x01`` — пустым серийным
номером. Значения паролей и токенов не меняются.

В корректном JSON такие символы приходят почти только экранированными, поэтому обычный запрос проверяется поиском по байтам и
передаётся дальше без разбора. Тело читается целиком, как его читает и FastAPI; объём ограничивает BodySizeLimitMiddleware.

Пример: ``app.add_middleware(CleanRequestTextMiddleware)`` — самый внутренний слой: тело читается только после проверки входа.
"""

from __future__ import annotations

import json
import re

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .body_limit import RequestBodyTooLarge
from .crud.audit_log import is_secret_field
from .request_path import route_path
from .text_safety import clean_tree

_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Экранированные \b, \f, \u00XX до 0x1F, суррогаты и U+FFFE/U+FFFF; те же «не-символы» и суррогаты сырыми байтами; нулевой байт —
# признак UTF-16/32, которые json.loads тоже принимает. Ложное срабатывание (эмодзи, «\\b» в тексте) стоит лишь разбора тела.
_SUSPECT = re.compile(rb"\\[bf]|\\u00[01]|\\u[dD][89a-fA-F]|\\u[fF]{3}[eEfF]|\xef\xbf[\xbe\xbf]|\xed[\xa0-\xbf]|\x00")


def clean_json_body(body: bytes) -> bytes:
    """Тело с очищенными строками. Менять нечего или это не JSON — исходные байты: ответ об ошибке формирует FastAPI."""
    if _SUSPECT.search(body) is None:
        return body
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return body
    # surrogatepass — как читает json.loads: в нетронутом значении (пароле) суррогат доходит до обработчика тем же, а не роняет слой
    return json.dumps(clean_tree(data, keep=is_secret_field), ensure_ascii=False).encode("utf-8", "surrogatepass")


async def _read_body(receive: Receive) -> tuple[bytes, Message | None]:
    """Всё тело запроса и сообщение, прервавшее чтение (клиент отключился), если оно было."""
    chunks: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return b"".join(chunks), message
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            return b"".join(chunks), None


class CleanRequestTextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in _METHODS or not route_path(scope).startswith("/api/"):
            await self.app(scope, receive, send)
            return
        try:
            body, interrupted = await _read_body(receive)
        except RequestBodyTooLarge as exc:  # слой снаружи ExceptionMiddleware: без перехвата предел тела отвечал бы 500
            await JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)(scope, receive, send)
            return
        if interrupted is not None:  # половину тела обработчику не отдаём
            return
        cleaned = clean_json_body(body)
        if cleaned is not body:
            MutableHeaders(scope=scope)["content-length"] = str(len(cleaned))
        pending: list[Message] = [{"type": "http.request", "body": cleaned, "more_body": False}]

        async def replay() -> Message:
            return pending.pop() if pending else await receive()

        await self.app(scope, replay, send)
