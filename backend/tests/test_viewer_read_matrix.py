"""Матрица чтений роли viewer по схеме OpenAPI (код-ревью 2.166.1, п. 2) — парная к test_read_only_invariants.py (запись).

Шлюз режет viewer только на методы записи, а закрытые для него разделы защищаются зависимостями внутри роутеров и обработчиков. Тест
обходит ВСЕ GET-операции схемы (для {resource} — по каждому ресурсу реестра) и сверяет фактические ответы с единым объявлением
services/auth/access_policy.py: закрытый GET обязан отвечать viewer 401/403, остальные — нет, а администратору не отказывает никто.
Забытая зависимость на объявленном закрытом пути и зависимость, не внесённая в объявление, падают здесь одинаково.

Запуск: pytest backend/tests/test_viewer_read_matrix.py -v
"""

from __future__ import annotations

from openapi_walk import fill_path, seed_path_values
from test_resources_access import _enable_auth_with_viewer, _headers

from app.main import app
from app.registry import MODEL_MAP
from app.services.auth.access_policy import ADMIN_ONLY_GET_PATHS, ADMIN_ONLY_RESOURCES, is_admin_only_read

DENIED = (401, 403)


def _get_cases() -> list[tuple[str, str | None, str]]:
    """(шаблон пути, ресурс или None, подставленный адрес) для каждой GET-операции схемы."""
    cases = []
    for path, item in app.openapi()["paths"].items():
        if "get" not in item:
            continue
        for resource in sorted(MODEL_MAP) if "{resource}" in path else [None]:
            cases.append((path, resource, path if resource is None else path.replace("{resource}", resource)))
    return cases


def _statuses(client, token: str, values: dict[str, str]) -> dict[tuple[str, str | None], int]:
    return {
        (path, resource): client.get(fill_path(url, values), headers=_headers(token)).status_code for path, resource, url in _get_cases()
    }


def test_the_walk_finds_the_get_endpoints():
    assert len(_get_cases()) > 100  # обход действительно видит ручки; иначе матрица ниже проверяла бы пустоту


def test_the_declared_admin_only_paths_are_real_operations():
    """Объявление не должно устаревать: каждый закрытый путь — настоящая GET-операция схемы, каждый ресурс — настоящий ресурс реестра."""
    paths = app.openapi()["paths"]
    for path in ADMIN_ONLY_GET_PATHS:
        assert "get" in paths.get(path, {}), f"{path} объявлен закрытым, но GET-операции с таким путём нет в схеме OpenAPI"
    assert ADMIN_ONLY_RESOURCES <= set(MODEL_MAP)


def test_a_viewer_is_denied_exactly_the_declared_admin_only_reads(client):
    values = seed_path_values(client)
    _, viewer_token = _enable_auth_with_viewer(client)

    mismatches = [
        f"GET {path}" + (f" [{resource}]" if resource else "") + f": viewer получил {status}, закрыт по объявлению: {expected}"
        for (path, resource), status in _statuses(client, viewer_token, values).items()
        if (status in DENIED) != (expected := is_admin_only_read(path, resource))
    ]

    assert mismatches == []


def test_an_admin_is_denied_no_read(client):
    values = seed_path_values(client)
    admin_token, _ = _enable_auth_with_viewer(client)

    denied = [
        f"GET {path} [{resource}]: {status}"
        for (path, resource), status in _statuses(client, admin_token, values).items()
        if status in DENIED
    ]

    assert denied == []


def test_the_role_is_checked_before_the_query_is_validated(client):
    """Зависимость маршрута срабатывает раньше разбора параметров: по коду ответа (403, а не 422) нельзя понять, что именно проверялось."""
    _, viewer_token = _enable_auth_with_viewer(client)
    response = client.get("/api/v1/resources/audit-log", params={"limit": 0}, headers=_headers(viewer_token))
    assert response.status_code == 403
