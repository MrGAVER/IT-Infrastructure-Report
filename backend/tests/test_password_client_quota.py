"""Квота одновременных проверок пароля на адрес: один клиент не занимает все общие слоты PBKDF2.

Запуск: pytest backend/tests/test_password_client_quota.py -v
"""

from __future__ import annotations

import pytest
from app.services.auth import login as login_module
from app.services.auth import passwords as passwords_module
from app.services.auth.passwords import password_hash_slot
from fastapi import HTTPException

LOGIN_URL = "/api/v1/auth/login"
PASSWORD = "Admin1234"
CLIENT = "127.0.0.1"  # адрес тестового клиента (conftest.client_factory)


def _status_when_entering(client_ip: str | None) -> int | None:
    try:
        with password_hash_slot(client_ip):
            return None
    except HTTPException as exc:
        return exc.status_code


def test_third_parallel_operation_of_one_address_is_429_while_others_pass():
    with password_hash_slot("10.0.0.1"), password_hash_slot("10.0.0.1"):
        with pytest.raises(HTTPException) as refused, password_hash_slot("10.0.0.1"):
            pass
        assert refused.value.status_code == 429
        assert refused.value.headers["Retry-After"] == "2"
        assert _status_when_entering("10.0.0.2") is None


def test_quota_is_released_when_the_block_raises_and_leaves_no_entries():
    with pytest.raises(RuntimeError), password_hash_slot("10.0.0.1"):
        raise RuntimeError("сбой внутри хеширования")

    assert dict(passwords_module._client_in_flight) == {}


@pytest.mark.parametrize(("client_ip", "quota"), [(None, 1), ("10.0.0.1", 0)], ids=["адрес неизвестен", "квота выключена"])
def test_quota_is_not_applied(override_settings, client_ip, quota):
    override_settings(auth_hash_client_quota=quota)

    with password_hash_slot(client_ip), password_hash_slot(client_ip), password_hash_slot(client_ip):
        pass


def _enable_auth(client) -> None:
    assert client.post("/api/v1/auth/users", json={"username": "admin", "password": PASSWORD, "role": "admin"}).status_code == 201
    assert client.put("/api/v1/auth/settings", json={"enabled": True}).status_code == 200


def test_login_over_quota_is_429_and_not_a_failed_attempt(client):
    _enable_auth(client)

    with password_hash_slot(CLIENT), password_hash_slot(CLIENT):
        response = client.post(LOGIN_URL, json={"username": "admin", "password": PASSWORD})

    assert response.status_code == 429, response.text
    assert response.json()["detail"]["code"] == "TOO_MANY_ATTEMPTS"
    assert len(login_module.login_throttle) == len(login_module.ip_throttle) == 0


def test_quota_is_skipped_behind_an_untrusted_proxy(client):
    """За прокси, которому uvicorn не доверяет, у всех один адрес: квота урезала бы вход всему офису."""
    _enable_auth(client)

    with password_hash_slot(CLIENT), password_hash_slot(CLIENT):
        response = client.post(LOGIN_URL, json={"username": "admin", "password": PASSWORD}, headers={"X-Forwarded-For": "192.0.2.7"})

    assert response.status_code == 200, response.text


def test_change_own_password_counts_against_the_same_quota(client):
    _enable_auth(client)
    token = client.post(LOGIN_URL, json={"username": "admin", "password": PASSWORD}).json()["token"]

    with password_hash_slot(CLIENT), password_hash_slot(CLIENT):
        response = client.put(
            "/api/v1/auth/me/password",
            json={"current_password": PASSWORD, "new_password": "Other1234x"},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 429, response.text
