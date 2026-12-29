"""Удаление протокола не уносит каскадом открытые порты групп портов

Revision ID: a9c4e7b12d58
Revises: e3a7c5d1b946
Create Date: 2026-12-28 00:00:00.000000

`protocol_catalog_id` в interface_group_open_ports и interface_group_subinterface_open_ports был объявлен с ON DELETE CASCADE:
удаление записи справочника «Протоколы и порты» молча забирало порты групп. Теперь внешний ключ без каскада, как у открытых
портов устройств и ИС: БД отклоняет удаление занятого протокола. Каскад по group_id / subinterface_id не меняется — порты
по-прежнему удаляются вместе с группой.

Порядок работы:
  1. Предпроверка: строки, ссылающиеся на несуществующий протокол (возможны только после правок в обход приложения), —
     миграция останавливается с понятным сообщением ДО изменений и данные сама не правит.
  2. PostgreSQL — замена ограничения под прежним именем. SQLite — пересборка таблиц через `batch_alter_table`: данные и индексы
     сохраняются (проверено тестом), триггеров на таблицах нет, на них самих никто не ссылается.

Идемпотентность: состояние определяется по схеме. downgrade() возвращает каскад; данные не меняются.
"""

import sqlalchemy as sa
from alembic import op

revision = "a9c4e7b12d58"
down_revision = "e3a7c5d1b946"
branch_labels = None
depends_on = None

TABLES = ("interface_group_open_ports", "interface_group_subinterface_open_ports")
COLUMN = "protocol_catalog_id"
REFERRED = "protocol_port_catalogs"
# Имя для безымянного внешнего ключа SQLite: без имени batch не может его удалить.
NAMING = {"fk": "fk_%(table_name)s_%(column_0_name)s"}


def _protocol_fk(bind, table: str):
    return next(fk for fk in sa.inspect(bind).get_foreign_keys(table) if fk["constrained_columns"] == [COLUMN])


def _cascades(bind, table: str) -> bool:
    return (_protocol_fk(bind, table)["options"].get("ondelete") or "").upper() == "CASCADE"


def _assert_no_orphans(bind, tables) -> None:
    problems = []
    for table in tables:
        count = bind.execute(sa.text(f"SELECT COUNT(*) FROM {table} WHERE {COLUMN} NOT IN (SELECT id FROM {REFERRED})")).scalar()
        if count:
            problems.append(f"{table}: {count}")
    if problems:
        raise RuntimeError(
            "Миграция a9c4e7b12d58 остановлена: есть открытые порты групп с несуществующим протоколом (" + "; ".join(problems) + "). "
            f"Удалите эти строки (DELETE FROM <таблица> WHERE {COLUMN} NOT IN (SELECT id FROM {REFERRED})) "
            "и повторите `alembic upgrade head`. Данные миграция не меняет."
        )


def _set_cascade(cascade: bool) -> None:
    bind = op.get_bind()
    tables = [table for table in TABLES if _cascades(bind, table) != cascade]
    if not tables:
        return
    ondelete = "CASCADE" if cascade else None
    if not cascade:
        _assert_no_orphans(bind, tables)
    for table in tables:
        if bind.dialect.name == "sqlite":
            name = f"fk_{table}_{COLUMN}"
            with op.batch_alter_table(table, recreate="always", naming_convention=NAMING) as batch:
                batch.drop_constraint(name, type_="foreignkey")
                batch.create_foreign_key(name, REFERRED, [COLUMN], ["id"], ondelete=ondelete)
        else:
            name = _protocol_fk(bind, table)["name"]
            op.drop_constraint(name, table, type_="foreignkey")
            op.create_foreign_key(name, table, REFERRED, [COLUMN], ["id"], ondelete=ondelete)


def upgrade():
    _set_cascade(False)


def downgrade():
    _set_cascade(True)
