"""Cookie сессии входа: выдача, снятие и чтение токена из запроса.

Зачем. Токен сессии раньше хранился в localStorage браузера, откуда его мог прочитать любой скрипт на странице (XSS) и унести.
HttpOnly-cookie недоступна JavaScript, поэтому интерфейс токена не видит вовсе: сервер ставит cookie при входе, браузер сам
прикладывает её к запросам, сервер снимает при выходе.

Заголовок `Authorization: Bearer` остаётся — для скриптов, Power Query и других клиентов не из браузера (токен по-прежнему возвращается
в теле ответа входа). Если есть и заголовок, и cookie, берётся заголовок: явная передача токена главнее неявной.

Атрибуты cookie:
* HttpOnly — не читается скриптом страницы;
* SameSite=Strict — браузер не отправляет cookie в запросах с других сайтов (CSRF);
* Path=/api (за префиксом — <префикс>/api) — не уходит с запросами за статикой интерфейса;
* Secure — только когда запрос пришёл по HTTPS (схема берётся из ASGI scope: за доверенным обратным прокси uvicorn подставляет её из
  X-Forwarded-Proto, см. FORWARDED_ALLOW_IPS). По HTTP флаг Secure сделал бы cookie невидимой для браузера, и вход не работал бы.
  Если TLS завершает прокси, которому uvicorn не доверяет, схема остаётся «http»: тогда INFRA_REGISTRY_COOKIE_SECURE=1 включает
  Secure принудительно (0 — выключает; по умолчанию «auto» — по схеме);
* Max-Age — срок жизни сессии (AUTH_SESSION_TTL_HOURS): cookie переживает перезапуск браузера ровно столько, сколько и сама сессия.

Префикс `__Host-` не используется по той же причине: он требует Secure, а реестр часто работает по HTTP внутри сети.

CSRF. Для Bearer защита не требовалась (чужая страница не может приложить заголовок), для cookie нужна. Её дают SameSite=Strict и
SameOriginGuardMiddleware (проверка Origin у запросов, меняющих данные, — закрывает и соседние поддомены, которые для SameSite
«тот же сайт»).
"""

from __future__ import annotations

from typing import Optional

from fastapi import Request, Response

from ... import config
from ..request_path import public_prefix
from ._common import extract_bearer, is_secure_transport

SESSION_COOKIE_NAME = "itr_session"
SESSION_COOKIE_PATH = "/api"


def _cookie_path(request: Request) -> str:
    """Path cookie — путь от корня сайта: за префиксом (--root-path /infra) браузер обращается к /infra/api."""
    return public_prefix(request.scope) + SESSION_COOKIE_PATH


def session_token_from_headers(authorization: Optional[str], cookie_token: Optional[str]) -> Optional[str]:
    """Токен сессии запроса: заголовок Authorization главнее cookie; пустые значения считаются отсутствующими.

    Если заголовок есть, но токен в нём недействителен, cookie не используется: явно переданный токен не «спасается» неявным."""
    bearer = extract_bearer(authorization)
    if bearer:
        return bearer
    return (cookie_token or "").strip() or None


def session_token_from_request(request: Request) -> Optional[str]:
    return session_token_from_headers(request.headers.get("authorization"), request.cookies.get(SESSION_COOKIE_NAME))


def set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        max_age=int(config.settings.auth_session_ttl_hours * 3600),  # снимок настроек читается в момент вызова
        path=_cookie_path(request),
        httponly=True,
        samesite="strict",
        secure=is_secure_transport(request.url.scheme),
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    """Просит браузер удалить cookie (те же Path/Secure, что при выдаче, иначе браузер сочтёт её другой cookie)."""
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path=_cookie_path(request),
        httponly=True,
        samesite="strict",
        secure=is_secure_transport(request.url.scheme),
    )
