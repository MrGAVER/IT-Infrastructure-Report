"""Шлюз доступа и CSRF за префиксом (uvicorn --root-path): защита видит тот же путь, что и маршрутизатор.

Запуск: pytest backend/tests/test_root_path_protection.py -v
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route, Router

from app import main as app_main
from app.services.request_path import route_path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
PREFIX = "/infra"
ADMIN = {"username": "admin", "password": "Admin1234"}


def _behind_prefix() -> TestClient:
    """Клиент, повторяющий uvicorn --root-path: в scope["path"] префикс остаётся, в scope["root_path"] он же."""
    return TestClient(app_main.app, base_url="http://localhost", root_path=PREFIX, client=("127.0.0.1", 50000))


def _enable_auth(client) -> None:
    assert client.post("/api/v1/auth/users", json={**ADMIN, "role": "admin"}).status_code == 201
    assert client.put("/api/v1/auth/settings", json={"enabled": True}).status_code == 200


def test_auth_gate_holds_behind_prefix(client):
    _enable_auth(client)
    prefixed = _behind_prefix()

    assert prefixed.get(f"{PREFIX}/api/v1/resources/buildings").status_code == 401
    assert prefixed.post(f"{PREFIX}/api/v1/resources/buildings", json={"name": "X"}).status_code == 401
    assert prefixed.get(f"{PREFIX}/api/v1/health").status_code == 200  # публичные пути остаются публичными


def test_csrf_guard_holds_behind_prefix(client):
    response = _behind_prefix().post(f"{PREFIX}/api/v1/resources/buildings", json={"name": "X"}, headers={"Origin": "http://evil.example"})

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "CROSS_ORIGIN_BLOCKED"


def test_api_headers_and_compression_behind_prefix(client):
    for index in range(30):  # ответ больше порога сжатия
        assert client.post("/api/v1/resources/buildings", json={"name": f"Здание {index}"}).status_code == 201

    response = _behind_prefix().get(f"{PREFIX}/api/v1/resources/buildings", headers={"Accept-Encoding": "gzip"})

    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-encoding"] == "gzip"


@pytest.mark.parametrize("fragment", ['scope["path"]', "scope['path']", 'scope.get("path"', "url.path.startswith"])
def test_request_path_is_read_in_one_place(fragment):
    """Трещотка: новый слой, сравнивающий сырой путь, снова обходился бы префиксом."""
    offenders = [
        str(file.relative_to(APP_DIR))
        for file in APP_DIR.rglob("*.py")
        if file.name != "request_path.py" and fragment in file.read_text(encoding="utf-8")
    ]
    assert offenders == []


@pytest.mark.parametrize(
    ("root_path", "path"),
    [("", "/api/v1/x"), ("/infra", "/infra/api/v1/x"), ("/infra", "/api/v1/x"), ("/api", "/api/api/v1/x")],
)
def test_route_path_is_the_path_the_router_matches(root_path, path):
    """Договор с приватной функцией Starlette: обновление, меняющее разбор пути маршрутизатором, уронит тест."""

    def echo(request: Request) -> PlainTextResponse:
        return PlainTextResponse(f"/{request.path_params['rest']}|{route_path(request.scope)}")

    client = TestClient(Router([Route("/{rest:path}", echo)]), base_url="http://localhost", root_path=root_path)

    matched, seen = client.get(path).text.split("|")

    assert matched == seen == "/api/v1/x"
