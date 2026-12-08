"""Единственный источник настроек — `config.settings` (код-ревью main 2026-12-02, п. 15).

Раньше `config.py` держал два источника правды: объект `Settings` и модульные псевдонимы его полей (`REPORT_DIR = settings.report_dir`),
которые десятки модулей импортировали по значению. Тест подменял псевдоним, а модуль, уже читавший `settings`, подмены не видел (и
наоборот): так изоляция каталога отчётов в тестах охватывала только архив аудита, а эндпоинты отчётов писали в общий каталог сессии.
Псевдонимы удалены; этот тест не даёт им вернуться:

* `config.py` не определяет модульных значений, производных от `settings` (кроме самого `settings`);
* ни приложение, ни alembic, ни launcher, ни тесты и скрипты CI не обращаются к удалённым именам — ни импортом по значению, ни через модуль
  (`config.REPORT_DIR`), ни через псевдоним модуля в тестах-помощниках.

Запуск: pytest backend/tests/test_config_single_source.py -v
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG = ROOT / "backend" / "app" / "config.py"
# backend/tests охвачен целиком: tests/tools содержит скрипты CI (pg_app_smoke.py), которые pytest не запускает и потому не поймал бы их поломку
SCANNED_DIRECTORIES = ("backend/app", "backend/alembic", "backend/tests")
SCANNED_FILES = ("launcher.py",)
EXCLUDED_PARTS = {"__pycache__", "versions"}  # миграции — исторические снимки, они config не читают

# Имена, которые были псевдонимами полей Settings и удалены: поле — то же имя в нижнем регистре (APP_DATA_DIR — data_dir).
REMOVED_ALIASES = frozenset(
    {
        "APP_DATA_DIR",
        "REPORT_DIR",
        "REPORT_RETENTION_DAYS",
        "AUDIT_RETENTION_DAYS",
        "DATABASE_URL",
        "REPORT_MAX_FILES",
        "DB_POOL_OPTIONS",
        "FRONTEND_DIR",
        "CORS_ALLOWED_ORIGINS",
        "FORWARDED_ALLOW_IPS",
        "ALLOWED_HOSTS",
        "ACCEPT_IP_HOSTS",
        "ALLOWED_CLIENTS",
        "MAX_REQUEST_BODY_BYTES",
        "SETUP_TOKEN",
        "CSP_POLICY",
        "AUTH_SESSION_TTL_HOURS",
        "AUTH_MAX_FAILED_ATTEMPTS",
        "AUTH_LOCKOUT_MINUTES",
        "AUTH_MIN_PASSWORD_LENGTH",
        "AUTH_LOCKOUT_KNOWN_CLIENT_BYPASS",
        "AUTH_KNOWN_CLIENT_DAYS",
        "ENABLE_DOCS",
    }
)
CONFIG_NAMES = ("config", "app_config")


def settings_derived_assignments(source: str) -> set[str]:
    """Имена модульных значений в config.py, вычисленных из `settings` (псевдонимы), кроме самого `settings`."""
    found = set()
    for node in ast.parse(source).body:
        if not (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)):
            continue
        name = node.targets[0].id
        if name != "settings" and any(isinstance(n, ast.Name) and n.id == "settings" for n in ast.walk(node.value)):
            found.add(name)
    return found


def removed_alias_uses(source: str) -> set[str]:
    """Обращения к удалённым псевдонимам: `from ..config import X` и `config.X` / `app_config.X` в коде (не в комментариях и строках)."""
    used = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[-1] == "config":
            used |= {a.name for a in node.names} & REMOVED_ALIASES
        elif (
            isinstance(node, ast.Attribute)
            and node.attr in REMOVED_ALIASES
            and isinstance(node.value, ast.Name)
            and node.value.id in CONFIG_NAMES
        ):
            used.add(node.attr)
    return used


def _python_files() -> list[Path]:
    files = [ROOT / name for name in SCANNED_FILES]
    for directory in SCANNED_DIRECTORIES:
        files += [path for path in (ROOT / directory).rglob("*.py") if not EXCLUDED_PARTS & set(path.parts)]
    return [path for path in files if path != CONFIG]


def test_config_defines_no_module_level_aliases_of_settings_fields():
    assert settings_derived_assignments(CONFIG.read_text(encoding="utf-8")) == set(), (
        "в config.py появился модульный псевдоним поля settings: читайте `config.settings.<поле>` в момент вызова"
    )


def test_no_application_code_uses_the_removed_aliases():
    offenders = {
        str(path.relative_to(ROOT)): sorted(uses)
        for path in _python_files()
        if (uses := removed_alias_uses(path.read_text(encoding="utf-8")))
    }
    assert offenders == {}, f"обращения к удалённым псевдонимам настроек: {offenders}"


def test_every_removed_alias_corresponds_to_a_settings_field():
    """Список удалённых имён не должен разойтись с полями Settings: опечатка в нём сделала бы страж бесполезным."""
    from app.config import Settings

    fields = {field for field in Settings.__dataclass_fields__}
    expected = {("data_dir" if name == "APP_DATA_DIR" else name.lower()) for name in REMOVED_ALIASES}
    assert expected <= fields, f"нет полей Settings: {sorted(expected - fields)}"


def test_scanners_find_the_patterns_and_ignore_comments_and_strings():
    config_source = "settings = Settings.from_env()\nREPORT_DIR = settings.report_dir\nOTHER = 5\nTUPLE = list(settings.allowed_hosts)\n"
    assert settings_derived_assignments(config_source) == {"REPORT_DIR", "TUPLE"}
    code = (
        "from ..config import REPORT_DIR, ensure_data_dirs\n"
        "from .. import config\n"
        "x = config.DATABASE_URL  # config.SETUP_TOKEN\n"
        "y = 'config.CSP_POLICY'\n"
        "z = config.settings.report_dir\n"
    )
    assert removed_alias_uses(code) == {"REPORT_DIR", "DATABASE_URL"}
