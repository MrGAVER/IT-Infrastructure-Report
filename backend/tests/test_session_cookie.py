"""Код-ревью main 2026-12-02, п. 3: сессия входа живёт в HttpOnly-cookie, а не в localStorage.

Раньше SPA хранила токен в localStorage, и любой XSS мог его прочитать и унести. Теперь сервер при входе ставит cookie
`itr_session` (HttpOnly — недоступна скрипту страницы; SameSite=Strict; Path=/api; Secure при HTTPS), а заголовок
Authorization: Bearer остаётся для скриптов и интеграций (токен по-прежнему возвращается в теле ответа входа). Заголовок главнее cookie.
Защиту от CSRF, которой у Bearer не было нужды, обеспечивают SameSite=Strict и SameOriginGuardMiddleware (проверка Origin у запросов,
меняющих данные).

Запуск: pytest backend/tests/test_session_cookie.py -v
"""

from __future__ import annotations

import pytest

from app.services.auth import SESSION_COOKIE_NAME
from app import config as app_config

API = "/api/v1"
ADMIN = ("admin", "Admin1234")
VIEWER = ("viewer1", "Viewer1234")


@pytest.fixture()
def cookie_client(client_factory):
    """Клиент, который хранит cookie как браузер; пользователи заведены, аутентификация включена, сессии нет."""
    client = client_factory(keep_cookies=True)
    for (username, password), role in ((ADMIN, "admin"), (VIEWER, "viewer")):
        assert client.post(f"{API}/auth/users", json={"username": username, "password": password, "role": role}).status_code == 201
    assert client.put(f"{API}/auth/settings", json={"enabled": True}).status_code == 200
    client.cookies.clear()
    return client


def _login(client, credentials=ADMIN):
    username, password = credentials
    return client.post(f"{API}/auth/login", json={"username": username, "password": password})


def _set_cookie(response) -> str:
    cookies = [value for value in response.headers.get_list("set-cookie") if value.startswith(f"{SESSION_COOKIE_NAME}=")]
    assert len(cookies) == 1, response.headers.get_list("set-cookie")
    return cookies[0]


class TestLoginSetsTheCookie:
    def test_cookie_is_httponly_strict_scoped_to_the_api_and_lasts_as_long_as_the_session(self, cookie_client):
        response = _login(cookie_client)
        assert response.status_code == 200
        header = _set_cookie(response)
        attributes = {part.strip().lower() for part in header.split(";")[1:]}
        assert {"httponly", "samesite=strict", "path=/api"} <= attributes
        assert f"max-age={int(app_config.settings.auth_session_ttl_hours * 3600)}" in attributes
        assert "secure" not in attributes, "по HTTP флаг Secure сделал бы cookie невидимой для браузера"
        assert header.split(";")[0] == f"{SESSION_COOKIE_NAME}={response.json()['token']}"

    def test_cookie_is_secure_when_the_request_came_over_https(self, cookie_client):
        response = cookie_client.post(f"https://testserver{API}/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
        assert response.status_code == 200
        assert "secure" in {part.strip().lower() for part in _set_cookie(response).split(";")[1:]}

    def test_the_token_is_still_in_the_body_for_scripts(self, cookie_client):
        assert _login(cookie_client).json()["token"]

    def test_a_failed_login_sets_no_cookie(self, cookie_client):
        response = cookie_client.post(f"{API}/auth/login", json={"username": ADMIN[0], "password": "wrong-passw0rd"})
        assert response.status_code == 401
        assert response.headers.get_list("set-cookie") == []


class TestCookieAuthenticates:
    def test_requests_without_a_header_are_authenticated_by_the_cookie(self, cookie_client):
        assert cookie_client.get(f"{API}/auth/me").status_code == 401, "до входа cookie нет"
        _login(cookie_client)
        me = cookie_client.get(f"{API}/auth/me")
        assert me.status_code == 200 and me.json()["user"]["username"] == "admin"
        assert cookie_client.get(f"{API}/resources/manufacturers").status_code == 200

    def test_a_garbage_cookie_is_a_401(self, cookie_client):
        cookie_client.cookies.set(SESSION_COOKIE_NAME, "not-a-real-token", domain="testserver.local", path="/api")
        assert cookie_client.get(f"{API}/auth/me", headers={"Cookie": f"{SESSION_COOKIE_NAME}=not-a-real-token"}).status_code == 401

    def test_the_bearer_header_still_works_without_any_cookie(self, cookie_client):
        token = _login(cookie_client).json()["token"]
        cookie_client.cookies.clear()
        assert cookie_client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    def test_the_header_wins_over_the_cookie(self, cookie_client):
        _login(cookie_client, ADMIN)  # cookie администратора
        viewer_token = cookie_client.post(f"{API}/auth/login", json={"username": VIEWER[0], "password": VIEWER[1]}).json()["token"]
        cookie_client.cookies.set(SESSION_COOKIE_NAME, "stale", domain="testserver.local", path="/api")
        me = cookie_client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {viewer_token}"})
        assert me.status_code == 200 and me.json()["user"]["username"] == "viewer1"

    def test_an_invalid_bearer_is_not_rescued_by_a_valid_cookie(self, cookie_client):
        _login(cookie_client)
        assert cookie_client.get(f"{API}/auth/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401


class TestLogoutAndSessions:
    def test_logout_revokes_the_session_and_clears_the_cookie(self, cookie_client):
        token = _login(cookie_client).json()["token"]
        response = cookie_client.post(f"{API}/auth/logout")
        assert response.status_code == 200
        cleared = _set_cookie(response).lower()
        assert "max-age=0" in cleared and "path=/api" in cleared
        assert cookie_client.get(f"{API}/auth/me").status_code == 401
        assert cookie_client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401, "токен отозван"

    def test_an_expired_or_unknown_cookie_is_removed_by_the_401(self, cookie_client):
        """Браузеру незачем хранить и отправлять cookie, с которой сервер уже не согласен."""
        response = cookie_client.get(f"{API}/auth/me", headers={"Cookie": f"{SESSION_COOKIE_NAME}=stale-token"})
        assert response.status_code == 401
        cleared = _set_cookie(response).lower()
        assert "max-age=0" in cleared and "path=/api" in cleared

    def test_a_rejected_bearer_header_does_not_touch_cookies(self, cookie_client):
        response = cookie_client.get(f"{API}/auth/me", headers={"Authorization": "Bearer nonsense"})
        assert response.status_code == 401
        assert response.headers.get_list("set-cookie") == []

    def test_the_session_list_marks_the_cookie_session_as_current(self, cookie_client):
        _login(cookie_client)
        sessions = cookie_client.get(f"{API}/auth/sessions").json()
        assert [item["current"] for item in sessions] == [True]

    def test_changing_the_own_password_keeps_the_cookie_session(self, cookie_client):
        _login(cookie_client)
        response = cookie_client.put(f"{API}/auth/me/password", json={"current_password": ADMIN[1], "new_password": "Another-passw0rd"})
        assert response.status_code == 200, response.text
        assert cookie_client.get(f"{API}/auth/me").status_code == 200


class TestCsrf:
    """Cookie уходит браузером и с чужих страниц; Strict это почти исключает, а проверка Origin закрывает остальное (поддомены)."""

    def test_a_cross_origin_write_with_a_valid_cookie_is_rejected(self, cookie_client):
        _login(cookie_client)
        response = cookie_client.post(
            f"{API}/resources/manufacturers", json={"name": "Чужой сайт"}, headers={"Origin": "https://evil.example"}
        )
        assert response.status_code == 403, response.text
        assert cookie_client.get(f"{API}/resources/manufacturers", params={"q": "Чужой сайт"}).json()["total"] == 0

    def test_a_same_origin_write_with_the_cookie_is_accepted(self, cookie_client):
        _login(cookie_client)
        response = cookie_client.post(f"{API}/resources/manufacturers", json={"name": "Свой сайт"}, headers={"Origin": "http://testserver"})
        assert response.status_code == 201, response.text

    def test_login_itself_rejects_a_cross_origin_request(self, cookie_client):
        """Login CSRF: чужая страница не должна вводить браузер жертвы в учётную запись атакующего."""
        response = cookie_client.post(
            f"{API}/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]}, headers={"Origin": "https://evil.example"}
        )
        assert response.status_code == 403
        assert response.headers.get_list("set-cookie") == []
