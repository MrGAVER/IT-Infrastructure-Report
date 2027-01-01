"""Заголовки обратного прокси, которым не доверяет uvicorn: предупреждение администратору и признак
«адрес клиента определён надёжно» для исключения «знакомый адрес» из блокировки учётной записи."""

from __future__ import annotations

import ipaddress
import logging
from typing import Optional

from fastapi import Request

from ... import config

# Имя логгера прежнее — «app.services.auth», как до нарезки модуля на пакет: настройки журнала и фильтры
# по этому имени продолжают работать. Логгер подмодуля с именем по умолчанию назывался бы «app.services.auth.proxy_headers».
logger = logging.getLogger("app.services.auth")

# uvicorn подставляет адрес клиента из X-Forwarded-For только тогда, когда TCP-соединение пришло с адреса из
# FORWARDED_ALLOW_IPS. Если прокси там не перечислен, у всех клиентов за ним один адрес — прокси: троттлинг входа
# (пара «адрес + логин» и счётчик адреса) становится общим, и неверные пароли нападающего задерживают вход настоящего
# администратора, а «знакомым» (см. lockout.is_known_client) оказывался бы любой. Настроить прокси за администратора программа не может,
# но может не полагаться на такой адрес: client_ip_is_reliable() ниже отключает для него исключение из блокировки учётной записи.
_proxy_headers_warned = False  # один раз на процесс: сообщение о конфигурации, а не журнал каждого запроса
_UNPARSED_HEADERS = frozenset({"Forwarded", "X-Real-IP"})  # заголовки, из которых uvicorn адрес клиента не берёт никогда


def _normalize_host(value: str) -> str:
    """Адрес без порта и скобок — так запись X-Forwarded-For разбирает uvicorn: «1.2.3.4:80» → «1.2.3.4», «[::1]:80» → «::1»."""
    value = value.strip()
    if value.startswith("["):
        end = value.find("]")
        return value[1:end] if end != -1 else value
    if value.count(":") == 1:
        return value.rsplit(":", 1)[0]
    return value


def _same_host(left: str, right: str) -> bool:
    try:
        return ipaddress.ip_address(left) == ipaddress.ip_address(right)
    except ValueError:
        return left.casefold() == right.casefold()


def _untrusted_proxy_header(request: Request) -> Optional[str]:
    """Имя прокси-заголовка, пришедшего от адреса, которому uvicorn НЕ доверяет, иначе None.

    К моменту работы middleware uvicorn уже мог заменить request.client на адрес из X-Forwarded-For (если соединение пришло
    с доверенного прокси), поэтому сравнивать client.host со списком FORWARDED_ALLOW_IPS нельзя: за правильно настроенным
    прокси адрес клиента там никогда не бывает, и предупреждение срабатывало бы на каждый запрос. Признак другой: при подмене
    адрес клиента — одна из записей самого заголовка; если заголовок пришёл, а адреса соединения среди его записей нет, значит
    uvicorn его не разбирал. Заголовки Forwarded (RFC 7239) и X-Real-IP uvicorn не разбирает вообще, поэтому за ними адрес клиента —
    всегда адрес прокси (прокси, который шлёт и X-Forwarded-For, и X-Real-IP, при верной настройке попадает в ветку выше).
    Значение заголовка (его присылает кто угодно) наружу не отдаётся."""
    client = request.client
    if client is None:
        return None
    entries = (_normalize_host(part) for value in request.headers.getlist("x-forwarded-for") for part in value.split(","))
    seen_entry = False
    for entry in entries:
        if not entry:
            continue
        seen_entry = True
        if _same_host(client.host, entry):
            return None
    if seen_entry:
        return "X-Forwarded-For"
    if "forwarded" in request.headers:
        return "Forwarded"
    return "X-Real-IP" if "x-real-ip" in request.headers else None


def client_ip_is_reliable(request: Optional[Request]) -> bool:
    """Можно ли считать request.client адресом самого клиента, а не прокси или NAT.

    Ложь, когда адреса нет вовсе или пришёл заголовок обратного прокси, которому uvicorn не доверяет (см. _untrusted_proxy_header):
    тогда у всех клиентов за этим прокси один адрес, и «знакомым» после первого же входа стал бы любой запрос через него. Истина — для
    прямого соединения без прокси-заголовков и для доверенного прокси (uvicorn уже подставил адрес клиента). Ложь здесь — безопасная
    сторона: исключение из блокировки просто не применяется. Прокси, который вовсе не шлёт заголовков, и клиенты за общим NAT
    этим признаком не распознать — для таких развёртываний есть INFRA_REGISTRY_AUTH_LOCKOUT_KNOWN_CLIENT_BYPASS=0
    (docs/features.md, «Аутентификация и авторизация»)."""
    return request is not None and request.client is not None and _untrusted_proxy_header(request) is None


def reliable_client_ip(request: Optional[Request]) -> Optional[str]:
    """Адрес самого клиента или None, если известен только адрес прокси (или никакой): ограничения «на адрес» тогда не
    применяют — иначе все клиенты за прокси делили бы один лимит."""
    if request is None or request.client is None or not client_ip_is_reliable(request):
        return None
    return request.client.host


def warn_once_if_proxy_untrusted(request: Request) -> None:
    """Однократное (на процесс) предупреждение в журнал сервера: пришёл заголовок обратного прокси от адреса, которого нет в
    FORWARDED_ALLOW_IPS. Запрос не блокируется и не меняется — это подсказка администратору, не защита."""
    global _proxy_headers_warned
    if _proxy_headers_warned:
        return
    header = _untrusted_proxy_header(request)
    if header is None:
        return
    _proxy_headers_warned = True
    hint = f" Заголовок {header} uvicorn не разбирает — настройте прокси на X-Forwarded-For." if header in _UNPARSED_HEADERS else ""
    logger.warning(
        "Запрос пришёл с заголовком %s от адреса %s, которому uvicorn не доверяет (FORWARDED_ALLOW_IPS: %s): адрес клиента "
        "остаётся адресом этого узла. Если это обратный прокси, у всех клиентов за ним один адрес — троттлинг входа (в том "
        "числе для настоящего администратора) и «знакомые» адреса считают их одним клиентом, а в журнале аудита и списке "
        "сессий будет адрес прокси. Перечислите адрес прокси в FORWARDED_ALLOW_IPS (docs/features.md, «Аутентификация и авторизация»).%s "
        "Сообщение выводится один раз за процесс.",
        header,
        request.client.host if request.client else "—",
        ", ".join(config.settings.forwarded_allow_ips) if config.settings.forwarded_allow_ips else "не задана, по умолчанию 127.0.0.1",
        hint,
    )
