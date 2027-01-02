"""Квота одновременных проверок пароля на адрес: один клиент не занимает все общие слоты PBKDF2.

Запуск: pytest backend/tests/test_password_client_quota.py -v
"""

from __future__ import annotations

import pytest
from app import config
from app.services.auth import login as login_module
from app.services.auth import passwords as passwords_module
from app.services.auth.passwords import HASH_SLOT_COUNT, password_hash_slot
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


@pytest.fixture
def quota_two(override_settings):
    """Квота 2 явно: сценарии ниже не зависят от значения по умолчанию."""
    override_settings(auth_hash_client_quota=2)


def test_default_quota_leaves_a_slot_to_other_addresses():
    assert 0 < config.settings.auth_hash_client_quota < HASH_SLOT_COUNT


def test_third_parallel_operation_of_one_address_is_429_while_others_pass(quota_two):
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


def test_login_over_quota_is_429_and_not_a_failed_attempt(client, quota_two):
    _enable_auth(client)

    with password_hash_slot(CLIENT), password_hash_slot(CLIENT):
        response = client.post(LOGIN_URL, json={"username": "admin", "password": PASSWORD})

    assert response.status_code == 429, response.text
    assert response.json()["detail"]["code"] == "TOO_MANY_ATTEMPTS"
    assert len(login_module.login_throttle) == len(login_module.ip_throttle) == 0


PROXY_HEADERS = [{"X-Real-IP": "192.0.2.7"}, {"Forwarded": "for=192.0.2.7"}, {"X-Forwarded-For": "192.0.2.7"}]


@pytest.mark.parametrize("headers", PROXY_HEADERS, ids=["X-Real-IP", "Forwarded", "X-Forwarded-For"])
def test_proxy_header_from_the_client_does_not_disable_quota(client, override_settings, headers):
    """Заголовок прокси может прислать кто угодно: он смягчает квоту, но последний слот остаётся другим адресам."""
    _enable_auth(client)
    override_settings(auth_hash_client_quota=HASH_SLOT_COUNT)  # занять все слоты, кроме одного

    with password_hash_slot(CLIENT), password_hash_slot(CLIENT), password_hash_slot(CLIENT):
        override_settings(auth_hash_client_quota=2)
        response = client.post(LOGIN_URL, json={"username": "admin", "password": PASSWORD}, headers=headers)
        assert _status_when_entering("10.0.0.2") is None

    assert response.status_code == 429, response.text


def test_quota_is_softer_behind_an_untrusted_proxy(client, override_settings):
    """За прокси, которому uvicorn не доверяет, у всех один адрес: квота в 1 слот урезала бы вход всему офису."""
    _enable_auth(client)
    override_settings(auth_hash_client_quota=1)
    credentials = {"username": "admin", "password": PASSWORD}

    with password_hash_slot(CLIENT):
        direct = client.post(LOGIN_URL, json=credentials)
        proxied = client.post(LOGIN_URL, json=credentials, headers={"X-Forwarded-For": "192.0.2.7"})

    assert direct.status_code == 429, direct.text
    assert proxied.status_code == 200, proxied.text


def test_change_own_password_with_a_proxy_header_is_still_limited(client, override_settings):
    _enable_auth(client)
    token = client.post(LOGIN_URL, json={"username": "admin", "password": PASSWORD}).json()["token"]
    override_settings(auth_hash_client_quota=HASH_SLOT_COUNT)

    with password_hash_slot(CLIENT), password_hash_slot(CLIENT), password_hash_slot(CLIENT):
        override_settings(auth_hash_client_quota=2)
        response = client.put(
            "/api/v1/auth/me/password",
            json={"current_password": PASSWORD, "new_password": "Other1234x"},
            headers={"Authorization": f"Bearer {token}", "X-Real-IP": "192.0.2.7"},
        )

    assert response.status_code == 429, response.text


def test_change_own_password_counts_against_the_same_quota(client, quota_two):
    _enable_auth(client)
    token = client.post(LOGIN_URL, json={"username": "admin", "password": PASSWORD}).json()["token"]

    with password_hash_slot(CLIENT), password_hash_slot(CLIENT):
        response = client.put(
            "/api/v1/auth/me/password",
            json={"current_password": PASSWORD, "new_password": "Other1234x"},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 429, response.text


def test_rotating_addresses_inside_one_ipv6_network_does_not_take_all_slots():
    """Внутри своей /64 клиент меняет адреса свободно — квота считает сеть, а не адрес."""
    with password_hash_slot("2001:db8:1:2::1"), password_hash_slot("2001:db8:1:2::2"), password_hash_slot("2001:db8:1:2::3"):
        assert _status_when_entering("2001:db8:1:2::4") == 429
        assert _status_when_entering("2001:db8:1:3::1") is None
        assert _status_when_entering("10.0.0.2") is None

    assert dict(passwords_module._client_in_flight) == {}


def test_ipv6_network_keeps_the_soft_limit_when_the_quota_is_tight(override_settings):
    """Та же /64 в локальной сети — весь сегмент: квота в 1 слот оставила бы офису одну проверку за раз."""
    override_settings(auth_hash_client_quota=1)

    with password_hash_slot("2001:db8::1"), password_hash_slot("2001:db8::2"), password_hash_slot("2001:db8::3"):
        assert _status_when_entering("2001:db8::4") == 429


def test_ipv4_mapped_addresses_are_counted_as_ipv4():
    """::ffff:a.b.c.d формально лежат в одной ::/64: без разворачивания все клиенты IPv4 стали бы одним."""
    with password_hash_slot("::ffff:10.0.0.1"), password_hash_slot("10.0.0.1"), password_hash_slot("::ffff:10.0.0.1"):
        assert _status_when_entering("10.0.0.1") == 429
        assert _status_when_entering("::ffff:10.0.0.2") is None
