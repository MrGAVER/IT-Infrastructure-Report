"""Код-ревью 2.164.0, п. 2: «прямой localhost» определяется не только чёрным списком заголовков прокси, но и белым списком Host.

Прокси на том же хосте, который не ставит X-Forwarded-For / Forwarded / X-Real-IP (а ставит X-Client-IP, CF-Connecting-IP,
True-Client-IP или ничего), делает адрес любого клиента loopback-ным. Раньше такой клиент мог создать администратора и включить
вход, закрыв реестр от владельца. Host у запроса через прокси остаётся внешним (имя сервера), поэтому он тоже должен быть локальным.

Запуск: pytest backend/tests/test_setup_localhost_host_check.py -v
"""

from __future__ import annotations

import pytest
from starlette.requests import Request

from app.services.auth.guards import _is_direct_localhost

ADMIN = {"username": "admin", "password": "Admin1234", "role": "admin"}


def _request(*, client_host: str = "127.0.0.1", host: str | None = "localhost:8000", extra: dict[str, str] | None = None) -> Request:
    headers = [(b"host", host.encode())] if host is not None else []
    headers += [(k.lower().encode(), v.encode()) for k, v in (extra or {}).items()]
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/users",
            "headers": headers,
            "query_string": b"",
            "client": (client_host, 50000),
        }
    )


@pytest.mark.parametrize("host", ["localhost", "LocalHost:8000", "127.0.0.1", "127.0.0.1:8000", "[::1]:8000", "::1"])
def test_local_host_names_are_direct_localhost(host):
    assert _is_direct_localhost(_request(host=host)) is True


@pytest.mark.parametrize(
    "host", ["reestr.corp.local", "reestr-pc:8000", "localhost.evil.example", "evil.example:8000", "localhost@evil.example", "", None]
)
def test_a_foreign_or_missing_host_is_not_direct_localhost(host):
    assert _is_direct_localhost(_request(host=host)) is False


@pytest.mark.parametrize("header", ["X-Client-IP", "CF-Connecting-IP", "True-Client-IP"])
def test_a_proxy_that_sets_only_unlisted_headers_is_caught_by_the_host(header):
    # Прокси на том же хосте: адрес клиента — 127.0.0.1, известных заголовков нет, зато Host — внешний.
    assert _is_direct_localhost(_request(host="reestr.corp.local", extra={header: "198.51.100.9"})) is False


def test_a_remote_client_cannot_borrow_a_local_host_name():
    assert _is_direct_localhost(_request(client_host="203.0.113.7", host="localhost")) is False


@pytest.mark.parametrize("header", ["X-Forwarded-For", "Forwarded", "X-Real-IP"])
def test_listed_proxy_headers_still_deny_even_with_a_local_host(header):
    assert _is_direct_localhost(_request(host="localhost", extra={header: "198.51.100.9"})) is False


def test_setup_through_the_real_app_is_denied_for_loopback_with_a_foreign_host(client):
    # «testserver» разрешён TrustedHostMiddleware тестового окружения, но не является локальным именем — как внешнее имя сервера за прокси.
    denied = client.post("/api/v1/auth/users", json=ADMIN, headers={"Host": "testserver", "X-Client-IP": "198.51.100.9"})
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "SETUP_ACCESS_DENIED"
    assert client.post("/api/v1/auth/users", json=ADMIN).status_code == 201  # с локальным Host (по умолчанию у клиента) — проходит


def test_a_correct_setup_token_still_admits_a_foreign_host(client, override_settings):
    token = "s3cr3t-" + "x" * 40
    override_settings(setup_token=token)
    admitted = client.post("/api/v1/auth/users", json=ADMIN, headers={"Host": "testserver", "X-Setup-Token": token})
    assert admitted.status_code == 201, admitted.text
