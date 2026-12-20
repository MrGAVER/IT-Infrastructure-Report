"""Константа верхнего уровня с одним именем и одним значением объявляется в `backend/app` один раз.

Предел длины SVG-иконки был объявлен дважды независимыми присваиваниями (`constants.py` и `diagram_export/_common.py`): валидатор записи
и экспорт диаграммы расходились бы при изменении одного из них — иконка проходила бы запись, а экспорт молча её отбрасывал. Тест ищет
имена в ВЕРХНЕМ_РЕГИСТРЕ, которым в нескольких модулях присвоено одно и то же числовое или строковое значение: у такой пары нет причины
жить отдельно, и менять её придётся в двух местах. Одно имя с РАЗНЫМИ значениями (`ENTITY = "connection"` и `ENTITY = "port-sync-rules"`)
— разные константы, их тест не трогает. Запуск: pytest backend/tests/test_constants_declared_once.py -v
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"

# Исключения: имя -> почему повтор допустим. Список только сокращается; новое повторное объявление — не повод дописать его сюда, а
# повод объявить значение один раз и импортировать.
ALLOWED_REPEATS: dict[str, str] = {
    "SETTINGS_ID": "у настроек аудита и настроек резервных копий отдельные таблицы с единственной строкой «singleton»",
}


def _is_constant_name(name: str) -> bool:
    return name.isupper() and not name.startswith("_") and any(char.isalpha() for char in name)


def _is_plain_value(node: ast.expr) -> bool:
    """Значение без вызовов и имён: литерал или арифметика над литералами (`256 * 1024`)."""
    return all(
        isinstance(child, (ast.Constant, ast.BinOp, ast.UnaryOp, ast.operator, ast.unaryop, ast.expr_context)) for child in ast.walk(node)
    )


def module_level_constants(source: str) -> dict[str, str]:
    """Имя -> значение (в виде `ast.dump`) для `NAME = <литерал>` и `NAME: int = <литерал>` верхнего уровня модуля."""
    found: dict[str, str] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if _is_plain_value(value):
            for target in targets:
                if isinstance(target, ast.Name) and _is_constant_name(target.id):
                    found[target.id] = ast.dump(value)
    return found


def repeated_constants(sources: dict[str, str]) -> dict[str, list[str]]:
    """Имя -> файлы, в которых оно объявлено с одним и тем же значением (модуль -> исходный текст на входе)."""
    seen: dict[tuple[str, str], list[str]] = defaultdict(list)
    for module, source in sources.items():
        for name, value in module_level_constants(source).items():
            seen[(name, value)].append(module)
    return {name: modules for (name, _value), modules in seen.items() if len(modules) > 1}


def _app_sources() -> dict[str, str]:
    return {str(path.relative_to(APP_DIR)): path.read_text(encoding="utf-8") for path in sorted(APP_DIR.rglob("*.py"))}


def test_no_constant_is_declared_twice_with_the_same_value():
    repeated = {name: files for name, files in repeated_constants(_app_sources()).items() if name not in ALLOWED_REPEATS}
    assert repeated == {}, f"константа объявлена в нескольких модулях — оставьте одно объявление и импортируйте его: {repeated}"


def test_the_guard_sees_a_repeat_and_ignores_different_values():
    sources = {
        "a.py": "LIMIT = 256 * 1024\nENTITY = 'a'\nT = TypeVar('T')\n_PRIVATE = 3\nlower = 4\n",
        "b.py": "LIMIT: int = 256 * 1024\nENTITY = 'b'\nT = TypeVar('T')\n_PRIVATE = 3\nlower = 4\n",
        "c.py": "LIMIT = 1\n",
    }
    assert repeated_constants(sources) == {"LIMIT": ["a.py", "b.py"]}


def test_every_allowed_repeat_still_repeats():
    """Исключение, которое перестало быть повтором, нужно убрать из списка."""
    still_repeated = repeated_constants(_app_sources())
    assert sorted(set(ALLOWED_REPEATS) - set(still_repeated)) == []
