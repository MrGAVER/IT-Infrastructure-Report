"""Охват статической проверки типов (`[tool.mypy]` в pyproject.toml) только растёт, а исключений `ignore_errors` нет.

mypy проверяет не весь backend, а перечисленные в `files` пакеты. Исключение модуля из проверки целиком — самый дешёвый способ заставить
проверку пройти, поэтому такие исключения не допускаются, а список проверяемых пакетов не сужается: пакет добавили в `files` — допишите его
в `REQUIRED_PACKAGES` (или `BODY_CHECKED_PACKAGES`).
Запуск: pytest backend/tests/test_mypy_scope.py -v
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Модули, у которых ошибки типов скрыты (`ignore_errors`). Сейчас таких нет: список пуст и остаётся пустым — новый модуль сюда не добавляют,
# его типизируют.
ALLOWED_IGNORED: frozenset[str] = frozenset()

# Пакеты, которые mypy обязан проверять (и с `disallow_untyped_defs`). Список только растёт.
REQUIRED_PACKAGES: tuple[str, ...] = (
    "backend/app/services/auth",
    "backend/app/config.py",
    "backend/app/services/crud",
    "backend/app/services/consistency",
    "backend/app/reporting",
)

# Пакеты, у которых проверяются тела функций (`check_untyped_defs`), но аннотации возврата не обязательны: эндпоинты FastAPI без
# response_model получили бы аннотацию возврата как модель ответа и изменили бы OpenAPI-схему. Список только растёт.
BODY_CHECKED_PACKAGES: tuple[str, ...] = ("backend/app/api",)


def _mypy_config() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["mypy"]


def _ignored_modules(config: dict) -> set[str]:
    return {module for override in config.get("overrides", []) if override.get("ignore_errors") for module in _as_list(override["module"])}


def _as_list(value: str | list[str]) -> list[str]:
    return [value] if isinstance(value, str) else list(value)


def test_the_ignore_errors_list_only_shrinks():
    extra = _ignored_modules(_mypy_config()) - ALLOWED_IGNORED
    assert not extra, f"в ignore_errors добавлены модули (их нужно типизировать, а не исключать): {sorted(extra)}"


def test_no_module_is_excluded_from_type_checking():
    assert not _ignored_modules(_mypy_config()), "в [tool.mypy] появились исключения ignore_errors — модуль нужно типизировать"


def test_every_ignored_module_still_exists():
    for module in _ignored_modules(_mypy_config()):
        assert (ROOT / "backend" / (module.replace(".", "/") + ".py")).exists(), f"исключён несуществующий модуль {module}"


def test_the_checked_scope_does_not_shrink():
    files = set(_mypy_config()["files"])
    required = set(REQUIRED_PACKAGES) | set(BODY_CHECKED_PACKAGES)
    assert required <= files, f"из files убраны пакеты: {sorted(required - files)}"


def test_untyped_defs_are_forbidden_in_every_required_package():
    config = _mypy_config()
    strict = {
        module for override in config["overrides"] if override.get("disallow_untyped_defs") for module in _as_list(override["module"])
    }
    for package in REQUIRED_PACKAGES:
        module = package.removeprefix("backend/").removesuffix(".py").replace("/", ".")
        assert module in strict or f"{module}.*" in strict, f"для {module} не включён disallow_untyped_defs"


def test_function_bodies_are_checked_in_the_api_package():
    config = _mypy_config()
    checked = {module for override in config["overrides"] if override.get("check_untyped_defs") for module in _as_list(override["module"])}
    for package in BODY_CHECKED_PACKAGES:
        module = package.removeprefix("backend/").replace("/", ".")
        assert f"{module}.*" in checked or module in checked, f"для {module} не включён check_untyped_defs"
