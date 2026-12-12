"""Код-ревью 2.164.0, п. 7: INFRA_REGISTRY_COOKIE_SECURE=auto|1|0 — Secure у cookie сессии и HSTS не только по схеме запроса.

Если TLS завершает прокси, не перечисленный в FORWARDED_ALLOW_IPS, uvicorn не доверяет его X-Forwarded-Proto: схема остаётся «http»,
cookie уходит без Secure, HSTS нет. Настройка задаёт защищённость явно; по умолчанию («auto») поведение прежнее — по схеме.

Запуск: pytest backend/tests/test_cookie_secure_setting.py -v
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.services.auth import SESSION_COOKIE_NAME
from app.services.auth._common import is_secure_transport
import test_session_cookie as session_cookie_tests
from test_session_cookie import ADMIN, API, _login, _set_cookie

cookie_client = session_cookie_tests.cookie_client  # та же фикстура: клиент с реальным хранением cookie


def _attributes(set_cookie: str) -> set[str]:
    return {part.strip().lower() for part in set_cookie.split(";")[1:]}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("auto", None),
        (" AUTO ", None),
        ("1", True),
        ("true", True),
        ("Yes", True),
        ("on", True),
        ("0", False),
        ("false", False),
        ("off", False),
    ],
)
def test_the_environment_value_is_parsed(value, expected):
    env = {} if value is None else {"INFRA_REGISTRY_COOKIE_SECURE": value}
    assert Settings.from_env(env).cookie_secure is expected


@pytest.mark.parametrize("value", ["2", "maybe", "secure", "tru"])
def test_a_typo_is_a_startup_error_not_a_silent_auto(value):
    with pytest.raises(ValueError, match="INFRA_REGISTRY_COOKIE_SECURE"):
        Settings.from_env({"INFRA_REGISTRY_COOKIE_SECURE": value})


@pytest.mark.parametrize(
    ("setting", "scheme", "expected"),
    [
        (None, "https", True),
        (None, "http", False),
        (True, "http", True),
        (True, "https", True),
        (False, "https", False),
        (False, "http", False),
    ],
)
def test_the_setting_overrides_the_scheme_only_when_it_is_not_auto(override_settings, setting, scheme, expected):
    override_settings(cookie_secure=setting)
    assert is_secure_transport(scheme) is expected


def test_default_is_auto(client):
    from app import config

    assert config.settings.cookie_secure is None


def test_forced_secure_marks_the_cookie_even_though_the_request_looks_like_http(cookie_client, override_settings):
    override_settings(cookie_secure=True)  # TLS завершает прокси, которому uvicorn не доверяет: схема в scope — «http»
    response = _login(cookie_client)
    assert response.status_code == 200
    assert "secure" in _attributes(_set_cookie(response))


def test_forced_secure_also_adds_hsts_to_plain_http_scope(cookie_client, override_settings):
    override_settings(cookie_secure=True)
    assert "strict-transport-security" in cookie_client.get(f"{API}/auth/me").headers


def test_auto_keeps_the_previous_behaviour(cookie_client):
    plain = _login(cookie_client)
    assert "secure" not in _attributes(_set_cookie(plain))
    assert "strict-transport-security" not in plain.headers
    secure = cookie_client.post(f"https://testserver{API}/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
    assert "secure" in _attributes(_set_cookie(secure))
    assert "strict-transport-security" in secure.headers


def test_forced_off_removes_secure_and_hsts_even_over_https(cookie_client, override_settings):
    override_settings(cookie_secure=False)
    response = cookie_client.post(f"https://testserver{API}/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
    assert response.status_code == 200
    assert "secure" not in _attributes(_set_cookie(response))
    assert "strict-transport-security" not in response.headers


def test_logout_removes_the_cookie_with_the_same_secure_flag(cookie_client, override_settings):
    override_settings(cookie_secure=True)
    token = _login(cookie_client).json()["token"]
    # Cookie с Secure по http клиент не отправляет (как браузер), поэтому сессию для выхода передаём заголовком.
    response = cookie_client.post(f"{API}/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    removed = [value for value in response.headers.get_list("set-cookie") if value.startswith(f"{SESSION_COOKIE_NAME}=")]
    assert removed and "secure" in _attributes(removed[0]), "иначе браузер сочтёт её другой cookie и не удалит"
