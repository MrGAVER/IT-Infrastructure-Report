"""Страж: каждая функция, которая фиксирует транзакцию, занимает блокировку записи ДО первого обращения к сессии.

Без этого новый путь «проверил, затем записал» на SQLite молча остаётся с гонкой (см. app/services/db_locks.py). Функция, которой
блокировка не нужна, вносится в EXEMPT вместе с причиной.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import app

APP_DIR = Path(app.__file__).parent
# Функции, чей первый вызов занимает блокировку записи (сами они начинаются с неё — это тоже проверяется ниже).
LOCKING_CALLS = frozenset({"lock_for_write", "lock_active_admins", "_lock_user_for_change"})

EXEMPT: dict[str, str] = {
    "api/preferences.py::update_global_preferences": "проверку и запись выполняет update_preferences; второй commit — только аудит",
    "services/auth/users.py::_commit_catching_username_conflict": "только commit: проверки выполняет вызывающий",
    "services/auth/users.py::create_user": "дубль имени отклоняет уникальный индекс; хеширование пароля не должно держать базу",
    "services/auth/users.py::change_own_password": "хеширование пароля долгое; счётчик неудач меняется атомарным UPDATE",
    "services/auth/sessions.py::create_session": "добавляет новую сессию; обрезка лишних идёт после записи",
    "services/auth/sessions.py::resolve_session": "чтение на каждом запросе; отметка активности не критична к порядку",
    "services/auth/sessions.py::revoke_session": "один DELETE",
    "services/auth/sessions.py::revoke_all_sessions": "один DELETE",
    "services/auth/sessions.py::revoke_all_sessions_except": "один DELETE",
    "services/auth/sessions.py::revoke_session_by_id": "один DELETE",
    "services/auth/sessions.py::cleanup_expired_sessions": "один DELETE",
    "services/auth/login.py::authenticate": "проверка пароля долгая; счётчики меняются атомарным UPDATE",
    "services/auth/lockout.py::register_failed_password": "атомарный UPDATE счётчика",
    "services/auth/settings.py::get_or_create_auth_settings": "читается шлюзом на каждом запросе; гонку вставки ловит IntegrityError",
    "services/audit_retention.py::get_or_create_audit_settings": "гонку вставки ловит IntegrityError",
    "services/audit_retention.py::purge_expired_entries": "пакетная очистка короткими транзакциями",
    "services/audit_retention.py::run_cleanup": "запуск забирается атомарным UPDATE (_claim_cleanup); архивация долгая",
    "services/audit_retention.py::_claim_cleanup": "атомарный UPDATE с условием",
    "services/audit_retention.py::_release_claim": "атомарный UPDATE с условием",
    "services/consistency/approvals.py::approve_finding": "расчёт проверок долгий; дубль отклоняет уникальный отпечаток",
    "services/consistency/approvals.py::approve_findings": "расчёт проверок долгий; дубль отклоняет уникальный отпечаток",
    "services/consistency/approvals.py::rekey_legacy_approvals": "только при старте приложения: базу держит одна копия",
    "services/port_sync_store.py::ensure_default_rules": "только при старте приложения: базу держит одна копия",
    "services/vlan_mode_cascade/apply.py::_apply_empty_plan": "вызывается из apply_vlan_mode_cascade под его блокировкой",
}


def _commits(function: ast.FunctionDef) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "commit"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "session"
        for node in ast.walk(function)
    )


def _first_session_use_locks(function: ast.FunctionDef) -> bool:
    nodes = [node for statement in function.body for node in ast.walk(statement)]
    uses = [node for node in nodes if isinstance(node, ast.Name) and node.id == "session"]
    if not uses:
        return False
    first = min(uses, key=lambda node: (node.lineno, node.col_offset))
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in LOCKING_CALLS and first in node.args
        for node in nodes
    )


def _functions() -> Iterator[tuple[str, ast.FunctionDef]]:
    for path in sorted([*(APP_DIR / "services").rglob("*.py"), *(APP_DIR / "api").rglob("*.py")]):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef):
                yield f"{path.relative_to(APP_DIR).as_posix()}::{node.name}", node


def test_every_committing_function_locks_before_reading():
    unprotected = [
        name for name, function in _functions() if _commits(function) and name not in EXEMPT and not _first_session_use_locks(function)
    ]
    assert unprotected == [], "добавьте lock_for_write(session) до первого обращения к сессии или внесите в EXEMPT с причиной"


def test_the_locking_helpers_themselves_lock_first():
    helpers = {name: function for name, function in _functions() if function.name in LOCKING_CALLS - {"lock_for_write"}}
    assert len(helpers) == len(LOCKING_CALLS) - 1
    assert [name for name, function in helpers.items() if not _first_session_use_locks(function)] == []


def test_exemptions_point_to_existing_committing_functions():
    committing = {name for name, function in _functions() if _commits(function)}
    assert sorted(set(EXEMPT) - committing) == []
