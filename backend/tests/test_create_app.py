"""Фабрика приложения create_app() и реестр процессного состояния AppRuntime (ревью 2.164.0, рекомендация 4).

Раньше приложение собиралось при импорте app.main: чтобы проверить сборку с другими настройками (документация API, список Host
и клиентов), тесты вручную повторяли install_http_security на пустом FastAPI. Фабрика собирает то же приложение из переданных настроек,
а ``app = create_app()`` остаётся целью запуска (uvicorn app.main:app).

Запуск: pytest backend/tests/test_create_app.py -v
"""

from __future__ import annotations

import dataclasses

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app as default_app
from app.main import create_app
from app.services.auth import guards, login
from app.services.runtime import AppRuntime


def _signature(application):
    """Маршруты по схеме OpenAPI: у вложенных роутеров FastAPI нет одинакового атрибута path, а схема строится из них же."""
    return sorted((path, tuple(sorted(item))) for path, item in application.openapi()["paths"].items())


def _client(application, host="localhost"):
    return TestClient(application, base_url=f"http://{host}")  # без «with»: жизненный цикл (БД) не запускается


def test_a_new_app_has_the_same_routes_and_middleware_as_the_default_one():
    built = create_app()
    assert built is not default_app
    assert _signature(built) == _signature(default_app)
    assert [m.cls.__name__ for m in built.user_middleware] == [m.cls.__name__ for m in default_app.user_middleware]


def test_the_state_carries_the_settings_the_networks_and_the_runtime():
    settings = dataclasses.replace(config.settings, allowed_clients=("127.0.0.1", "192.168.1.0/24"))
    built = create_app(settings)
    assert built.state.settings is settings
    assert [str(network) for network in built.state.allowed_client_networks] == ["127.0.0.1/32", "192.168.1.0/24"]
    assert isinstance(built.state.runtime, AppRuntime)


def test_api_documentation_follows_the_settings_used_to_build_the_app():
    assert _client(default_app).get("/openapi.json").status_code == 404  # по умолчанию выключена
    documented = create_app(dataclasses.replace(config.settings, enable_docs=True))
    response = _client(documented).get("/openapi.json")
    assert response.status_code == 200 and response.json()["info"]["version"]
    assert _client(documented).get("/docs").status_code == 200


def test_the_host_check_follows_the_settings_used_to_build_the_app():
    # До шлюза аутентификации (он читает БД) доходит только допустимый Host: отказ по Host — 400 раньше любого обращения к данным.
    strict = create_app(dataclasses.replace(config.settings, allowed_hosts=("registry.example",)))
    assert _client(strict, host="localhost").get("/api/no-such-endpoint").status_code == 400
    assert _client(strict, host="registry.example").get("/openapi.json").status_code != 400
    assert _client(default_app, host="localhost").get("/openapi.json").status_code != 400


def test_the_client_filter_follows_the_settings_used_to_build_the_app():
    closed = create_app(dataclasses.replace(config.settings, allowed_clients=("10.1.2.0/24",)))
    refused = TestClient(closed, base_url="http://localhost", client=("203.0.113.7", 50000))
    assert refused.get("/api/no-such-endpoint").status_code == 403


def test_a_malformed_client_list_fails_when_the_app_is_built_not_silently():
    with pytest.raises(ValueError):
        create_app(dataclasses.replace(config.settings, allowed_clients=("not-an-address",)))


# --- AppRuntime ------------------------------------------------------------------------------------------------------------


def test_the_runtime_is_live_and_sees_a_replaced_instance(monkeypatch):
    runtime = AppRuntime()
    assert runtime.login_throttle is login.login_throttle
    assert runtime.setup_token_throttle is guards.setup_token_throttle

    replacement = type(login.login_throttle)(free_attempts=1000)
    monkeypatch.setattr(login, "login_throttle", replacement)  # контракт пакета auth: подмена в читающем модуле

    assert runtime.login_throttle is replacement


def test_reset_clears_every_kind_of_process_state(monkeypatch):
    runtime = AppRuntime()
    for _ in range(30):
        runtime.login_throttle.record_failure(("203.0.113.7", "admin"))
        runtime.ip_throttle.record_failure("203.0.113.7")
        runtime.setup_token_throttle.record_failure("203.0.113.7")
    assert runtime.login_throttle.retry_after(("203.0.113.7", "admin")) > 0
    flag_resets = []
    monkeypatch.setattr("app.services.runtime._auth_settings.reset_auth_enabled_cache", lambda: flag_resets.append(True))
    cleared = []
    for name in ("plan_cache", "export_cache"):
        monkeypatch.setattr(getattr(runtime, name).__class__, "clear", lambda self, _name=name: cleared.append(_name))

    runtime.reset()

    assert runtime.login_throttle.retry_after(("203.0.113.7", "admin")) == 0
    assert runtime.ip_throttle.retry_after("203.0.113.7") == 0
    assert runtime.setup_token_throttle.retry_after("203.0.113.7") == 0
    assert sorted(cleared) == ["export_cache", "plan_cache"]
    assert flag_resets == [True]
