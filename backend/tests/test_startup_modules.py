"""Стартовые проверки, обработчики ошибок БД и раздача интерфейса живут в своих модулях, а main.py только их подключает.

Раньше `main.py` (450 строк) совмещал сборку приложения, пять предупреждений о конфигурации, три обработчика ошибок БД и SPA-фоллбэк:
новая стартовая проверка заставляла править композиционный корень, а проверить её без импорта всего приложения было нельзя.
Запуск: pytest backend/tests/test_startup_modules.py -v
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from app import startup_checks
from app.error_handlers import install_error_handlers
from app.spa import install_frontend
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import DataError, OperationalError

from app.services.integrity import ReferencedRecordError

MAIN = Path(__file__).resolve().parent.parent / "app" / "main.py"
CHECKS = [
    "warn_if_insecure_server_config",
    "warn_if_remote_access_without_auth",
    "warn_if_host_check_disabled",
    "warn_if_weak_secrets",
    "warn_if_multiple_workers",
]


def test_run_startup_checks_runs_every_check_once_with_the_right_arguments(monkeypatch):
    calls: list[tuple] = []
    for name in CHECKS:
        monkeypatch.setattr(startup_checks, name, lambda *args, _name=name: calls.append((_name, args)))
    networks: list = []

    startup_checks.run_startup_checks(True, networks)

    assert [name for name, _ in calls] == CHECKS
    arguments = dict(calls)
    assert arguments["warn_if_insecure_server_config"] == (True,)
    assert arguments["warn_if_remote_access_without_auth"] == (True, networks)
    assert arguments["warn_if_host_check_disabled"] == (True,)
    assert arguments["warn_if_weak_secrets"] == () and arguments["warn_if_multiple_workers"] == ()


def test_main_does_not_define_checks_or_handlers_itself():
    """Защита от возврата: проверка конфигурации или обработчик ошибки, дописанные в main.py, ломают этот тест."""
    defined = {
        node.name for node in ast.parse(MAIN.read_text(encoding="utf-8")).body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert not {name for name in defined if name.startswith(("_warn_if_", "warn_if_"))}
    assert not {name for name in defined if name.endswith("_handler") or name == "spa_fallback"}


def test_install_error_handlers_registers_the_three_database_handlers():
    application = FastAPI()
    install_error_handlers(application)
    assert {ReferencedRecordError, DataError, OperationalError} <= set(application.exception_handlers)


def test_install_error_handlers_answers_409_for_a_referenced_record():
    application = FastAPI()
    install_error_handlers(application)

    @application.get("/boom")
    def boom():
        raise ReferencedRecordError([("device_interfaces", 3)])

    response = TestClient(application).get("/boom")
    assert response.status_code == 409
    assert "device_interfaces: 3" in str(response.json())


@pytest.fixture()
def dist(tmp_path, override_settings):
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (folder / "index.html").write_text("<html>SPA</html>", encoding="utf-8")
    override_settings(frontend_dir=folder)
    return folder


def test_install_frontend_serves_assets_and_falls_back_to_index_for_client_routes(dist):
    application = FastAPI()
    install_frontend(application, dist)
    client = TestClient(application)

    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/vms").text == "<html>SPA</html>"
    assert client.get("/api/unknown").status_code == 404


def test_install_frontend_without_an_assets_folder_still_registers_the_fallback(tmp_path, override_settings):
    folder = tmp_path / "empty-dist"
    folder.mkdir()
    (folder / "index.html").write_text("<html>X</html>", encoding="utf-8")
    override_settings(frontend_dir=folder)
    application = FastAPI()
    install_frontend(application, folder)
    assert TestClient(application).get("/anything").text == "<html>X</html>"
