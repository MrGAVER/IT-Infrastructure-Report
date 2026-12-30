"""Интерфейс под префиксом (uvicorn --root-path /infra, прокси префикс срезает): пути страницы, ассеты и cookie сессии.

Запуск: pytest backend/tests/test_url_prefix.py -v
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.services.request_path import public_prefix

BUILT_INDEX = Path(__file__).resolve().parents[2] / "frontend-vue" / "index.html"
ADMIN = {"username": "admin", "password": "Admin1234"}
PAGE = """<!doctype html><html><head>
<meta name="app-base" content="" />
<link rel="icon" href="/favicon.ico" /><link rel="preconnect" href="//fonts.example" />
<script type="module" src="/assets/app.js"></script>
</head><body></body></html>"""


def _client(root_path: str) -> TestClient:
    return TestClient(app_main.app, base_url="http://localhost", root_path=root_path, client=("127.0.0.1", 50000))


@pytest.fixture()
def dist(tmp_path, override_settings, client_factory):
    """Приложение с подставной сборкой интерфейса вместо настоящей."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("export {}", encoding="utf-8")
    (tmp_path / "index.html").write_text(PAGE, encoding="utf-8")
    override_settings(frontend_dir=tmp_path)
    return tmp_path


@pytest.mark.parametrize(("root_path", "expected"), [("", ""), ("/", ""), ("/infra", "/infra"), ("infra/", "/infra"), ("//a/b//", "/a/b")])
def test_public_prefix_is_normalised(root_path, expected):
    assert public_prefix({"type": "http", "root_path": root_path}) == expected


@pytest.mark.parametrize("path", ["/infra/", "/infra/diagrams/42"])
def test_page_under_prefix_points_every_local_path_at_the_prefix(dist, path):
    html = _client("/infra").get(path).text

    assert 'content="/infra"' in html
    assert 'src="/infra/assets/app.js"' in html and 'href="/infra/favicon.ico"' in html
    assert 'href="//fonts.example"' in html  # чужой хост не трогаем


def test_page_without_prefix_is_served_unchanged(dist):
    assert _client("").get("/devices").text == PAGE


def test_prefix_is_escaped_in_the_page(dist):
    assert '"><x' not in _client('/a"><x').get('/a"><x/').text


def test_the_real_index_html_has_the_placeholder_the_server_fills():
    assert '<meta name="app-base" content="" />' in BUILT_INDEX.read_text(encoding="utf-8")


def test_session_cookie_works_behind_prefix(client):
    assert client.post("/api/v1/auth/users", json={**ADMIN, "role": "admin"}).status_code == 201
    assert client.put("/api/v1/auth/settings", json={"enabled": True}).status_code == 200
    browser = _client("/infra")  # cookie-хранилище httpx соблюдает Path, как браузер

    login = browser.post("/infra/api/v1/auth/login", json=ADMIN)

    assert "Path=/infra/api" in login.headers["set-cookie"]
    assert browser.get("/infra/api/v1/resources/buildings").status_code == 200
    logout = browser.post("/infra/api/v1/auth/logout")
    assert "Path=/infra/api" in logout.headers["set-cookie"]
    assert browser.get("/infra/api/v1/resources/buildings").status_code == 401
