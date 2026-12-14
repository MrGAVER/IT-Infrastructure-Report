"""Мелкие помощники, общие для модулей пакета auth: текущее время, адрес клиента запроса и разбор заголовка Authorization."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Optional

from fastapi import HTTPException, Request

from ... import config
from ...constants import ErrorCode
from ..timeutil import utcnow_naive


# ---------------------------------------------------------------------------
# Время: SQLite/SQLAlchemy отбрасывают tzinfo при round-trip через DateTime без
# timezone=True (проверено эмпирически), поэтому все datetime здесь — naive UTC.
# Сравнение naive с aware кидает TypeError, а не тихо считает их равными — лучше
# держать всё в одном представлении, чем ловить это в проде на первой проверке
# истечения сессии.
# ---------------------------------------------------------------------------
def naive_utc_now() -> datetime:
    return utcnow_naive()


def is_secure_transport(scheme: str) -> bool:
    """Защищённое ли соединение — для флага Secure у cookie сессии и заголовка HSTS. По умолчанию («auto») решает схема запроса,
    а INFRA_REGISTRY_COOKIE_SECURE=1/0 переопределяет её: за TLS-прокси, которому uvicorn не доверяет (FORWARDED_ALLOW_IPS), схема
    остаётся «http», хотя клиент пришёл по HTTPS. Одно место для обоих потребителей, чтобы cookie и HSTS не расходились."""
    configured = config.settings.cookie_secure
    return scheme == "https" if configured is None else configured


def request_client_ip(request: Optional[Request]) -> Optional[str]:
    return request.client.host if request is not None and request.client else None


def extract_bearer(header: Optional[str]) -> Optional[str]:
    """Токен из заголовка `Authorization: Bearer <токен>` или None, если схема другая либо токена нет.

    Схема аутентификации в RFC 7235 нечувствительна к регистру (`bearer`, `BEARER` — та же схема), токен — после первого пробела; пробелы
    вокруг токена отбрасываются. Единственное место разбора: его используют и шлюз (gate.py), и роутер (api/auth.py) — раньше у каждого
    была своя регистрозависимая копия.

    Пример:
        extract_bearer("bearer abc123")  # "abc123"
        extract_bearer("Basic abc123")   # None
        extract_bearer("Bearer ")        # None
    """
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    return (token.strip() or None) if scheme.lower() == "bearer" else None


def too_many_attempts(message_template: str, wait: float) -> HTTPException:
    """429 TOO_MANY_ATTEMPTS с Retry-After для троттлинга подбора (вход, токен установки).

    `message_template` содержит `{seconds}` — число секунд ожидания, округлённое вверх (не меньше одной): то же значение уходит в
    заголовок Retry-After. Общий для всех троттлингов, чтобы формат ответа не расходился."""
    retry_after = max(1, math.ceil(wait))
    return HTTPException(
        429,
        {"message": message_template.format(seconds=retry_after), "code": ErrorCode.TOO_MANY_ATTEMPTS},
        headers={"Retry-After": str(retry_after)},
    )
