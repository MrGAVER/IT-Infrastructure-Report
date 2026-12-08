"""Регистронезависимая уникальность имени пользователя: колонка users.username_key

Revision ID: d7b3f9a2c418
Revises: c9e4a71b3d58
Create Date: 2026-12-03 00:00:00.000000

Раньше уникальным был только users.username с учётом регистра («Admin» и «admin» различались), а запрет дубля держался на проверке в
коде, которую при гонке двух запросов обходили. Теперь рядом с именем хранится username_key = имя без пробелов по краям и в нижнем
регистре (str.casefold на стороне Python — SQL lower() в SQLite не умеет в кириллицу), уникальный в БД. Тот же ключ считает модель
(app.models.normalize_username).

Перенос данных. Ключи существующих пользователей вычисляются в Python. Если два имени дают один ключ («Admin» и «admin»), миграция
ПРЕРЫВАЕТСЯ до любых изменений схемы с сообщением, какие записи конфликтуют: какое из имён оставить, решает человек (переименовать или
удалить лишнюю запись в приложении, затем повторить обновление). Автоматически переименовывать учётные записи нельзя: это меняет
логин, который человек вводит при входе.

Миграция идемпотентна, как и соседние: если колонка и ограничение уже есть (база создана по моделям), они пропускаются; недостающие
ключи заполняются. Колонка и ограничение добавляются через batch_alter_table (на SQLite — пересборка таблицы).

downgrade() снимает ограничение и колонку; учётные записи остаются.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d7b3f9a2c418"
down_revision = "c9e4a71b3d58"
branch_labels = None
depends_on = None

TABLE = "users"
COLUMN = "username_key"
CONSTRAINT = "uq_users_username_key"
KEY_LENGTH = 450  # casefold может утроить длину имени (150 символов)


def _key(username: str) -> str:
    """Та же нормализация, что app.models.normalize_username (копия: миграция не должна меняться вместе с приложением)."""
    return username.strip().casefold()


def _fail_on_duplicates(users: list[tuple[str, str]]) -> None:
    groups: dict[str, list[str]] = {}
    for _user_id, username in users:
        groups.setdefault(_key(username), []).append(username)
    conflicts = [names for names in groups.values() if len(names) > 1]
    if conflicts:
        listing = "; ".join(" и ".join(f"«{name}»" for name in names) for names in conflicts)
        raise RuntimeError(
            "Миграция d7b3f9a2c418 остановлена: имена пользователей различаются только регистром или пробелами по краям — "
            f"{listing}. Переименуйте или удалите лишние учётные записи в приложении и повторите обновление; "
            "схема базы не менялась."
        )


def _has_unique_on_key(inspector: sa.Inspector) -> bool:
    return any(constraint["column_names"] == [COLUMN] for constraint in inspector.get_unique_constraints(TABLE)) or any(
        index["unique"] and index["column_names"] == [COLUMN] for index in inspector.get_indexes(TABLE)
    )


def upgrade() -> None:
    bind = op.get_bind()
    users = [(row[0], row[1]) for row in bind.execute(sa.text(f"SELECT id, username FROM {TABLE}")).all()]
    _fail_on_duplicates(users)  # до любых изменений схемы

    inspector = sa.inspect(bind)
    if COLUMN not in {column["name"] for column in inspector.get_columns(TABLE)}:
        op.add_column(TABLE, sa.Column(COLUMN, sa.String(length=KEY_LENGTH), nullable=True))
    for user_id, username in users:
        bind.execute(sa.text(f"UPDATE {TABLE} SET {COLUMN} = :key WHERE id = :id"), {"key": _key(username), "id": user_id})

    inspector = sa.inspect(bind)
    with op.batch_alter_table(TABLE) as batch:
        batch.alter_column(COLUMN, existing_type=sa.String(length=KEY_LENGTH), nullable=False)
        if not _has_unique_on_key(inspector):
            batch.create_unique_constraint(CONSTRAINT, [COLUMN])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if COLUMN not in {column["name"] for column in inspector.get_columns(TABLE)}:
        return
    named = {constraint["name"] for constraint in inspector.get_unique_constraints(TABLE)}
    with op.batch_alter_table(TABLE) as batch:
        if CONSTRAINT in named:
            batch.drop_constraint(CONSTRAINT, type_="unique")
        batch.drop_column(COLUMN)
