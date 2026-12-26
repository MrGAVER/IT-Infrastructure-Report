"""Снимок удалённого в журнале аудита: колонка audit_log.snapshot

Revision ID: e3a7c5d1b946
Revises: d7b3f9a2c418
Create Date: 2026-12-26 00:00:00.000000

Каскадное удаление устройства и информационной системы сохраняет все удалённые строки (JSON), чтобы их можно было восстановить вручную.
Колонка отдельная, а не часть details: details показывается в таблице журнала и участвует в поиске, а снимок бывает в сотни килобайт.

Миграция идемпотентна, как и соседние: если колонка уже есть (база создана по моделям), она пропускается.
downgrade() удаляет колонку вместе со снимками.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e3a7c5d1b946"
down_revision = "d7b3f9a2c418"
branch_labels = None
depends_on = None


def _has_column() -> bool:
    return any(column["name"] == "snapshot" for column in sa.inspect(op.get_bind()).get_columns("audit_log"))


def upgrade() -> None:
    if not _has_column():
        op.add_column("audit_log", sa.Column("snapshot", sa.Text(), nullable=True))


def downgrade() -> None:
    if _has_column():
        op.drop_column("audit_log", "snapshot")
