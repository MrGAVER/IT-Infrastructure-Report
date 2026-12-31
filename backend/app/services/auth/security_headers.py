"""Заголовки безопасности ответов: базовый набор против MIME-sniffing и кликджекинга, изоляция окна и ресурсов (COOP/CORP),
Permissions-Policy, Content-Security-Policy и Strict-Transport-Security (только для запросов по HTTPS).

Ставит их один слой — SecurityHeadersMiddleware, САМЫЙ внешний в приложении (main.py): заголовки получает любой ответ, в том числе
сформированный внутренними слоями — 400 проверки Host, 403 проверки клиента и origin, 413 предела тела запроса, 401/403 шлюза
доступа. Раньше их дополнительно ставил сам шлюз (with_security_headers) — дублирование убрано вместе с переходом шлюза на
чистый ASGI.

apply_security_headers пишет через ``setdefault``: заголовок, уже выставленный обработчиком или обратным прокси,
не перезаписывается и не дублируется.

Пример: ``app.add_middleware(SecurityHeadersMiddleware)`` — после install_http_security(...): последний добавленный слой
в Starlette самый внешний.
"""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ... import config
from ..request_path import route_path
from ._common import is_secure_transport

_SECURITY_HEADERS = {
    # Базовый набор против MIME-sniffing и кликджекинга для встроенного Vue-интерфейса.
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    # Интерфейс и API отдаются с одного origin и не встраиваются в чужие страницы: окно не делится с чужими документами,
    # ресурсы не подключаются чужими страницами (CORS-запросы разрешённого фронтенда Vite эта политика не затрагивает).
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    # Реестру не нужны камера, микрофон, геолокация и платёжные API: отключены, чтобы внедрённый скрипт их не запросил.
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
}

# HSTS ставится только на ответы по HTTPS (по HTTP браузер заголовок игнорирует). Схему берём из scope: за доверенным обратным
# прокси uvicorn подставляет её из X-Forwarded-Proto (FORWARDED_ALLOW_IPS); за недоверенным TLS-прокси защищённость задаёт
# INFRA_REGISTRY_COOKIE_SECURE (_common.is_secure_transport). Полгода без includeSubDomains и preload: на соседних
# поддоменах организации может быть HTTP, а запрет возврата к HTTP для всего домена на год — слишком дорогая ошибка настройки.
# Прокси, который сам ставит HSTS (например, с preload), не перезаписывается (setdefault).
HSTS_VALUE = "max-age=15552000"

# Swagger UI/ReDoc подгружают скрипты и стили со сторонних CDN — строгая политика сломала бы
# страницы документации, а данных реестра на них нет.
_CSP_EXEMPT_PATHS = frozenset({"/docs", "/redoc", "/docs/oauth2-redirect", "/openapi.json"})

# Ответы API несут данные реестра; статические файлы интерфейса (/assets/…) кэшируются как обычно.
_NO_STORE_PREFIX = "/api/"


def apply_security_headers(headers: MutableHeaders, path: str = "", scheme: str = "") -> None:
    """Дописывает недостающие заголовки безопасности; уже стоящие не трогает (регистр имени не важен).

    scheme — схема запроса из ASGI scope: «https» включает Strict-Transport-Security,
    если INFRA_REGISTRY_COOKIE_SECURE не переопределяет."""
    for header, value in _SECURITY_HEADERS.items():
        headers.setdefault(header, value)
    if is_secure_transport(scheme):
        headers.setdefault("Strict-Transport-Security", HSTS_VALUE)
    # Content-Security-Policy — второй рубеж после DOMPurify: токен сессии в HttpOnly-cookie, и XSS его не прочтёт, но выполнит
    # запросы от имени вошедшего и вынесет данные реестра. Политику можно заменить или отключить через INFRA_REGISTRY_CSP
    # (см. config.settings.csp_policy) — например, когда её выставляет обратный прокси.
    if config.settings.csp_policy and path not in _CSP_EXEMPT_PATHS:
        headers.setdefault("Content-Security-Policy", config.settings.csp_policy)
    # Данные реестра не должны оседать в кэше браузера и промежуточных прокси — на общем компьютере их потом откроет следующий
    # пользователь. setdefault: ответ, у которого обработчик сам задал Cache-Control, остаётся как есть.
    if path.startswith(_NO_STORE_PREFIX):
        headers.setdefault("Cache-Control", "no-store")


class SecurityHeadersMiddleware:
    """Самый внешний слой: заголовки получают и ответы, сформированные внутренними middleware (400/401/403/413)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":  # lifespan и websocket заголовков ответа не имеют
            await self.app(scope, receive, send)
            return
        path = route_path(scope)
        scheme = scope.get("scheme", "")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])  # по ASGI заголовки в начале ответа необязательны
                apply_security_headers(MutableHeaders(scope=message), path, scheme)
            await send(message)

        await self.app(scope, receive, send_with_headers)
