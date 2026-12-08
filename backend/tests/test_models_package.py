"""Код-ревью main 2026-12-02, п. 15: `models/` разбит на пакет `app/models/` по предметным областям.

Тест держит три свойства разбиения, без которых оно бы тихо испортилось:
* все модули подключены в `__init__` — иначе таблица не попадёт в `Base.metadata`, а миграции и `create_all` её не увидят;
* каждая модель доступна как `app.models.X` (так её импортирует весь остальной код);
* модули независимы друг от друга (общая только `base`) и не разрастаются обратно в один файл.

Запуск: pytest backend/tests/test_models_package.py -v
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import app.models as models_package
from app.models import Base

MODELS_DIR = Path(__file__).resolve().parent.parent / "app" / "models"
MODULES = sorted(path for path in MODELS_DIR.glob("*.py") if path.name != "__init__.py")
MAX_MODULE_LINES = 400  # сейчас наибольший — около 270 строк; рост до одного файла на 1100 строк возвращает проблему п. 15


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_every_table_declared_in_a_module_is_registered_in_the_metadata():
    declared = {name for path in MODULES for name in re.findall(r'__tablename__ = "(\w+)"', _source(path))}
    assert declared, "в модулях пакета не найдено ни одной таблицы"
    assert declared == set(Base.metadata.tables), "модуль не подключён в app/models/__init__.py или таблица объявлена не в пакете"


@pytest.mark.parametrize("path", MODULES, ids=lambda path: path.stem)
def test_every_class_of_a_module_is_exported_by_the_package(path: Path):
    tree = ast.parse(_source(path))
    classes = [node.name for node in tree.body if isinstance(node, ast.ClassDef)]
    not_exported = [name for name in classes if not hasattr(models_package, name) or name not in models_package.__all__]
    assert not_exported == [], f"{path.name}: не экспортировано из app.models: {not_exported}"


@pytest.mark.parametrize("path", MODULES, ids=lambda path: path.stem)
def test_modules_are_independent_of_each_other_except_for_the_base(path: Path):
    """Связи моделей — внешние ключи-строки, relationship() нет: модуль не должен тянуть класс из соседнего."""
    tree = ast.parse(_source(path))
    sibling_imports = [
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module not in (None, "base")
    ]
    assert sibling_imports == [], f"{path.name} импортирует соседние модули моделей: {sibling_imports}"
    assert "relationship(" not in _source(path)


@pytest.mark.parametrize("path", MODULES, ids=lambda path: path.stem)
def test_no_module_grows_back_into_a_monolith(path: Path):
    assert len(_source(path).splitlines()) <= MAX_MODULE_LINES, f"{path.name} длиннее {MAX_MODULE_LINES} строк: разбейте по смыслу"


def test_the_old_single_file_does_not_come_back():
    assert not (MODELS_DIR.parent / "models.py").exists(), "app/models/ рядом с пакетом app/models/ — импорт станет неоднозначным"
