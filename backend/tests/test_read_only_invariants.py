"""Инварианты безопасных операций (рекомендация 1 ревью 2.164.0): их проверяет обход схемы OpenAPI, а не список эндпоинтов вручную.

1. Ни один GET не выполняет INSERT/UPDATE/DELETE. Безопасный метод с побочной записью обходит роль viewer (шлюз auth/gate.py
   проверяет только POST/PUT/PATCH/DELETE) и защиту от CSRF (SameOriginGuardMiddleware): так и работал GET .../export?persist_export.
2. Роль viewer не меняет состояние ни одним методом записи, кроме POST из READ_ONLY_POST_PATHS (формирование отчётов и просмотр плана)
   и самообслуживания (вход, свой пароль, свои настройки, своя сессия — списки шлюза). Новый записывающий эндпоинт,
   добавленный без проверки роли, падает здесь сам.

Запуск: pytest backend/tests/test_read_only_invariants.py -v
"""

from __future__ import annotations

import pytest

from openapi_walk import deref, fill_path, seed_path_values
from test_resources_access import _enable_auth_with_viewer, _headers

from app.main import app
from app.registry import MODEL_MAP
from app.services.auth import READ_ONLY_POST_PATHS
from app.services.auth.gate import ROLE_CHECK_EXEMPT_PATHS, ROLE_CHECK_EXEMPT_PREFIXES

WRITING_STATEMENTS = frozenset({"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "ALTER", "DROP"})
WRITE_METHODS = ("post", "put", "patch", "delete")
TEMPLATE_GENERATE = "/api/v1/report-templates/{template_id}/generate"
# Вход — публичный путь; остальное самообслуживание шлюз перечисляет сам (смена своего пароля, свои настройки, отзыв своей сессии):
# берём его списки, а не копию, чтобы исключения не расходились с настоящими.
PUBLIC_PATHS = frozenset({"/api/v1/auth/login"})


def _schema_default(spec: dict, schema: dict):
    schema = deref(spec, schema)
    if "enum" in schema:
        return schema["enum"][0]
    return {"integer": 1, "number": 1, "boolean": False}.get(schema.get("type"), "a")


def _required_query(spec: dict, operation: dict) -> dict:
    parameters = [deref(spec, parameter) for parameter in operation.get("parameters", [])]
    return {p["name"]: _schema_default(spec, p.get("schema", {})) for p in parameters if p.get("in") == "query" and p.get("required")}


# Обязательный параметр format принимает только известные значения: подстановка произвольной строки отбивалась бы проверкой формата
# ещё до записи, и инвариант не доходил бы до кода, который мог бы записать. Поэтому GET с таким параметром выполняется по каждому формату.
FORMAT_SAMPLES = ("svg", "drawio", "vsdx", "xlsx", "docx")


def _query_variants(query: dict) -> list[dict]:
    if "format" not in query:
        return [query]
    return [{**query, "format": value} for value in FORMAT_SAMPLES]


def _get_cases() -> list:
    spec = app.openapi()
    cases = []
    for path, item in spec["paths"].items():
        operation = item.get("get")
        if operation is None:
            continue
        resources = sorted(MODEL_MAP) if "{resource}" in path else [None]
        for resource in resources:
            url = path if resource is None else path.replace("{resource}", resource)
            cases.append(pytest.param(url, _required_query(spec, operation), id=f"GET {url}"))
    return cases


def _writing(statements: list[str]) -> list[str]:
    return [
        s.strip()[:120] for s in statements if s.strip().split(None, 1)[:1] and s.strip().split(None, 1)[0].upper() in WRITING_STATEMENTS
    ]


def test_the_walk_finds_the_get_endpoints():
    assert len(_get_cases()) > 100  # обход действительно видит ручки; иначе инвариант ниже проверял бы пустоту


@pytest.mark.parametrize(("url", "query"), _get_cases())
def test_no_get_endpoint_writes_to_the_database(client, db_session, sql_log, url, query):
    values = seed_path_values(client)
    target = fill_path(url, values)
    start = len(sql_log)

    for variant in _query_variants(query):
        try:
            client.get(target, params=variant)
        except Exception:  # noqa: BLE001 — сбой обработчика здесь не предмет проверки; важно, что он не успел записать
            db_session.rollback()

    assert _writing(sql_log[start:]) == [], f"GET {url} выполнил запись в БД"


def _allowed_for_viewer(method: str, path: str) -> bool:
    if method == "post" and (path in READ_ONLY_POST_PATHS or path == TEMPLATE_GENERATE):
        return True
    return path in PUBLIC_PATHS or path in ROLE_CHECK_EXEMPT_PATHS or path.startswith(ROLE_CHECK_EXEMPT_PREFIXES)


def _write_operations() -> list:
    """Операции записи, закрытые для viewer. Разрешённые по замыслу отбираются здесь, при сборе параметров, а не pytest.skip на лету:
    CI считает пропуски (INFRA_REGISTRY_MAX_UNEXPECTED_SKIPS), и «разрешено по замыслу» — не пропуск, а отсутствие случая."""
    spec = app.openapi()
    found = []
    for path, item in spec["paths"].items():
        resources = sorted(MODEL_MAP) if "{resource}" in path else [None]
        for method in WRITE_METHODS:
            if method not in item or _allowed_for_viewer(method, path):
                continue
            for resource in resources:
                url = path if resource is None else path.replace("{resource}", resource)
                found.append(pytest.param(method, path, url, id=f"{method.upper()} {url}"))
    return found


def test_the_exemptions_are_real_operations():
    """Исключения не должны устаревать: каждый разрешённый путь — настоящая операция схемы, иначе список надо чистить."""
    paths = app.openapi()["paths"]
    for path in PUBLIC_PATHS | ROLE_CHECK_EXEMPT_PATHS | {TEMPLATE_GENERATE} | set(READ_ONLY_POST_PATHS):
        assert path in paths, f"{path} есть в исключениях, но нет в схеме OpenAPI"
    assert any(path.startswith(ROLE_CHECK_EXEMPT_PREFIXES) for path in paths)


@pytest.mark.parametrize(("method", "path", "url"), _write_operations())
def test_a_viewer_cannot_change_state_by_any_write_method(client, db_session, sql_log, method, path, url):
    values = seed_path_values(client)
    _, viewer_token = _enable_auth_with_viewer(client)
    start = len(sql_log)

    response = client.request(method.upper(), fill_path(url, values), json={}, headers=_headers(viewer_token))

    assert response.status_code in (401, 403), f"{method.upper()} {url}: viewer получил {response.status_code}"
    assert _writing(sql_log[start:]) == []
