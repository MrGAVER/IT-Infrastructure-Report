"""Убирает из сохранённых текстов символы, недопустимые в XML

Revision ID: b7d2f4a9c1e6
Revises: a9c4e7b12d58
Create Date: 2026-12-30 00:00:00.000000

Один такой символ (например, перенос строки Shift+Enter из Word) ломал формирование отчётов и экспорт диаграмм у всех
пользователей. Новые значения чистятся на входе, эта миграция исправляет уже сохранённые.

Порядок работы:
  1. Во всех таблицах читаются строковые колонки, кроме ключей; изменяются только строки с такими символами.
  2. Разрыв строки и разрыв страницы заменяются пробелом, остальное удаляется. В JSON-колонках символы экранированы,
     поэтому значение разбирается и собирается заново.
  3. Если очищенное значение нарушает уникальность (рядом уже есть такое же), к нему дописывается номер « (2)».

Повторный запуск ничего не меняет. downgrade() пуст: удалённые символы не восстанавливаются (перед миграцией EXE и Docker
делают копию базы SQLite).
"""

import json
import logging
import re

import sqlalchemy as sa
from alembic import op

revision = "b7d2f4a9c1e6"
down_revision = "a9c4e7b12d58"
branch_labels = None
depends_on = None

# Копия правила services/text_safety: миграция не зависит от кода приложения.
FORBIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
SEPARATORS = str.maketrans({"\x0b": " ", "\x0c": " "})
JSON_COLUMNS = {
    ("app_preferences", "value"),
    ("diagram_layouts", "node_positions"),
    ("diagram_layouts", "viewport"),
    ("report_templates", "config"),
    ("report_template_versions", "config"),
    ("saved_diagrams", "scope_filter"),
}
SUFFIX_ATTEMPTS = 100

logger = logging.getLogger("alembic.runtime.migration")


def _clean(value: str) -> str:
    return FORBIDDEN.sub("", value.translate(SEPARATORS))


def _clean_json(node):
    if isinstance(node, str):
        return _clean(node)
    if isinstance(node, list):
        return [_clean_json(item) for item in node]
    if isinstance(node, dict):
        return {_clean(key): _clean_json(item) for key, item in node.items()}
    return node


def _cleaned(table: str, column: str, value: str) -> str:
    if (table, column) in JSON_COLUMNS:
        try:
            data = json.loads(value)
        except ValueError:
            return _clean(value)
        fixed = _clean_json(data)
        return value if fixed == data else json.dumps(fixed, ensure_ascii=False)
    return _clean(value)


def _text_columns(table: sa.Table) -> list:
    return [
        column
        for column in table.columns
        if isinstance(column.type, sa.String) and not column.primary_key and not column.foreign_keys
    ]


def _dirty_rows(bind, table: sa.Table, columns: list) -> list:
    """(значения первичного ключа, исправления) только для строк, где есть что менять: в памяти не копится вся таблица."""
    keys = list(table.primary_key.columns)
    found = []
    for row in bind.execute(sa.select(*keys, *columns)).mappings():
        changes = {}
        for column in columns:
            value = row[column.name]
            if isinstance(value, str):
                fixed = _cleaned(table.name, column.name, value)
                if fixed != value:
                    changes[column.name] = fixed
        if changes:
            found.append(({key.name: row[key.name] for key in keys}, changes))
    return found


def _update(bind, table: sa.Table, key: dict, name: str, value: str) -> None:
    """По одной колонке: номер получает только та, где очищенное значение совпало с уже имеющимся."""
    where = sa.and_(*(table.c[column] == item for column, item in key.items()))
    length = getattr(table.c[name].type, "length", None)
    candidate = value
    for number in range(2, SUFFIX_ATTEMPTS):
        try:
            with bind.begin_nested():  # PostgreSQL после нарушения ограничения без savepoint прерывает всю транзакцию
                bind.execute(table.update().where(where).values({name: candidate}))
            return
        except sa.exc.IntegrityError:
            suffix = f" ({number})"
            candidate = (value[: length - len(suffix)] if length else value) + suffix
    logger.warning("Таблица %s, строка %s, колонка %s: не очищена — нарушается уникальность", table.name, key, name)


def upgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    metadata.reflect(bind)
    for table in metadata.sorted_tables:
        columns = _text_columns(table)
        if table.name == "alembic_version" or not columns or not list(table.primary_key.columns):
            continue
        for key, changes in _dirty_rows(bind, table, columns):
            for name, value in changes.items():
                _update(bind, table, key, name, value)


def downgrade() -> None:
    pass
