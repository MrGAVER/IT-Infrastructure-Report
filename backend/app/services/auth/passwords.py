"""Пароли: хеширование PBKDF2, проверка и правила стойкости.

Самоописывающийся формат хеша и выбор hashlib.pbkdf2_hmac вместо bcrypt/argon2 объяснены в докстринге пакета
(services/auth/__init__.py) и в hash_password."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Optional

from fastapi import HTTPException

from ... import config
from ...constants import ErrorCode
from ._common import too_many_attempts
from .common_passwords import COMMON_PASSWORDS

PBKDF2_ALGORITHM = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 600_000  # рекомендация OWASP для PBKDF2-HMAC-SHA256; хеши с меньшим числом итераций пересчитываются при входе
_SALT_BYTES = 16

# Не больше стольких одновременных операций PBKDF2 на весь процесс. Эндпоинты с паролями синхронные и работают в общем
# пуле потоков (по умолчанию ~40); одно хеширование — около полусекунды CPU, и без предела два десятка параллельных
# запросов заняли бы весь пул: API перестало бы отвечать, в том числе на вход. Предел общий для входа, создания
# пользователя, смены пароля администратором и смены собственного пароля (контракт — tests/test_password_hash_slot_shared.py).
HASH_SLOT_COUNT = 4
_HASH_SLOTS = threading.BoundedSemaphore(HASH_SLOT_COUNT)


# Сколько проверок пароля сейчас идёт с каждого адреса; записи с нулём удаляются, поэтому память не растёт с числом адресов.
_client_in_flight: Counter[str] = Counter()
_client_guard = threading.Lock()
_CLIENT_RETRY_SECONDS = 2


def _quota_key(client_ip: str) -> tuple[str, bool]:
    """Ключ квоты и признак «за ключом может быть много клиентов».

    IPv6 считается по сети /64: внутри неё один клиент свободно меняет адреса. В локальной сети та же /64 — это весь сегмент,
    поэтому для неё действует мягкий предел. ::ffff:a.b.c.d — это IPv4: без разворачивания все такие адреса лежали бы в одной ::/64."""
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        return client_ip, False
    if address.version == 4:
        return client_ip, False
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped), False
    return f"{ipaddress.IPv6Address(int(address) >> 64 << 64)}/64", True


@contextmanager
def _client_quota(client_ip: Optional[str], reliable: bool) -> Iterator[None]:
    """Не больше config.settings.auth_hash_client_quota одновременных операций на ключ (см. _quota_key); сверх — 429 с Retry-After.

    Если за ключом могут быть многие (сеть IPv6 или reliable=False — см. proxy_headers.client_ip_is_reliable), предел поднимается
    до HASH_SLOT_COUNT - 1. Отключать квоту нельзя: заголовок прокси клиент может прислать сам. Без адреса и при квоте 0
    ограничения нет."""
    limit = config.settings.auth_hash_client_quota
    if client_ip is None or limit <= 0:
        yield
        return
    key, shared = _quota_key(client_ip)
    if shared or not reliable:
        limit = max(limit, HASH_SLOT_COUNT - 1)
    with _client_guard:
        if _client_in_flight[key] >= limit:
            raise too_many_attempts(
                "Слишком много одновременных проверок пароля с этого адреса. Повторите через {seconds} с.", _CLIENT_RETRY_SECONDS
            )
        _client_in_flight[key] += 1
    try:
        yield
    finally:
        with _client_guard:
            _client_in_flight[key] -= 1
            if not _client_in_flight[key]:
                del _client_in_flight[key]


@contextmanager
def password_hash_slot(client_ip: Optional[str] = None, *, reliable: bool = True) -> Iterator[None]:
    """Занимает один из _HASH_SLOTS на время хеширования или проверки пароля; свободных нет — 503 с Retry-After.
    Сначала проверяется квота адреса client_ip (429), чтобы один клиент не занял все общие слоты.
    Слот и квота освобождаются всегда, в том числе при исключении внутри блока. Отказ не считается неудачной попыткой ввода
    пароля: тот, кому отказали, пароль ещё не проверял. Внутрь блока — только само вычисление PBKDF2,
    без обращений к БД: слот не должен удерживаться дольше хеширования."""
    with _client_quota(client_ip, reliable):
        slots = _HASH_SLOTS  # тот же объект и на release, даже если модульное имя подменили посреди запроса
        if not slots.acquire(blocking=False):
            raise HTTPException(503, "Сервер занят проверкой паролей, повторите позже.", headers={"Retry-After": "2"})
        try:
            yield
        finally:
            slots.release()


def hash_password(password: str) -> str:
    """'<алгоритм>$<итерации>$<соль-b64>$<хеш-b64>' — самоописывающийся формат: при повышении
    PBKDF2_ITERATIONS в будущей версии старые хеши не ломаются, а прозрачно пересчитываются на
    следующий успешный вход (см. needs_rehash + login.authenticate)."""
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"{PBKDF2_ALGORITHM}${PBKDF2_ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    """hmac.compare_digest — таймингобезопасное сравнение: посимвольный '==' на разной длине
    совпадения давал бы микроскопическую, но реальную для локальной сети утечку через тайминг."""
    try:
        algorithm, iterations_s, salt_b64, hash_b64 = stored.split("$")
        if algorithm != PBKDF2_ALGORITHM:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        iterations = int(iterations_s)
        # Вычисление — под тем же try: число итераций из повреждённого хеша (0, отрицательное, не помещающееся в C long) pbkdf2_hmac
        # отвергает ValueError/OverflowError, а это «пароль не подошёл», а не 500 на экране входа.
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    except (ValueError, TypeError, OverflowError):
        return False
    return hmac.compare_digest(candidate, expected)


def needs_rehash(stored: str) -> bool:
    try:
        algorithm, iterations_s, _salt, _hash = stored.split("$")
        return algorithm != PBKDF2_ALGORITHM or int(iterations_s) < PBKDF2_ITERATIONS
    except ValueError:
        return True


def validate_password_strength(password: str, *, username: Optional[str] = None) -> None:
    """Правила стойкости при создании и смене пароля: длина, не равен имени, есть буква и цифра, не из словаря частых паролей.
    Нарушение — HTTPException(422, code=WEAK_PASSWORD). Уже заданные пароли не перепроверяются (хеш необратим)."""
    if len(password) < config.settings.auth_min_password_length:
        raise HTTPException(
            422,
            {
                "message": f"Пароль должен быть не короче {config.settings.auth_min_password_length} символов.",
                "code": ErrorCode.WEAK_PASSWORD,
            },
        )
    if username and password.casefold() == username.strip().casefold():
        raise HTTPException(
            422,
            {
                "message": "Пароль не должен совпадать с именем пользователя.",
                "code": ErrorCode.WEAK_PASSWORD,
            },
        )
    if not (any(c.isalpha() for c in password) and any(c.isdigit() for c in password)):
        raise HTTPException(
            422,
            {
                "message": "Пароль должен содержать и буквы, и цифры.",
                "code": ErrorCode.WEAK_PASSWORD,
            },
        )
    if password.casefold() in COMMON_PASSWORDS:
        raise HTTPException(
            422,
            {
                "message": "Слишком распространённый пароль: его подбирают в первую очередь. Придумайте другой.",
                "code": ErrorCode.WEAK_PASSWORD,
            },
        )
