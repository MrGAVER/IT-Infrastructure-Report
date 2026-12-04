"""Код-ревью main 2026-12-02, п. 8: регистронезависимая уникальность имени пользователя гарантирует база, а не только проверка в коде.

Раньше уникальным был только `users.username` с учётом регистра, а «Admin» и «admin» различались; запрет дубля держался на полном
переборе таблицы в Python (find_user_by_username) и при гонке двух запросов не срабатывал. Теперь рядом с именем хранится
`username_key` — имя без пробелов по краям и в нижнем регистре (str.casefold: SQLite lower() не умеет кириллицу), уникальное в БД.
Ключ вычисляет сама модель при любом присвоении `username`, поэтому ни один путь создания пользователя его не пропустит.

Запуск: pytest backend/tests/test_username_key.py -v
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from migration_support import migrate
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from app.constants import ErrorCode
from app.models import User, normalize_username
from app.services import auth as auth_module
from app.services.auth import users as users_module

STRONG_PASSWORD = "Correct-Horse-9!"
PREVIOUS_REVISION = "c9e4a71b3d58"


class TestKeyIsComputedByTheModel:
    @pytest.mark.parametrize(
        ("username", "key"),
        [("Admin", "admin"), ("  Admin  ", "admin"), ("ИВАН Иванов", "иван иванов"), ("Straße", "strasse"), ("a06", "a06")],
    )
    def test_key_is_stripped_and_casefolded(self, username, key):
        assert normalize_username(username) == key
        assert User(username=username, password_hash="x").username_key == key

    def test_renaming_updates_the_key(self):
        user = User(username="Old", password_hash="x")
        user.username = "NewName"
        assert user.username_key == "newname"


class TestDatabaseEnforcesUniqueness:
    def test_case_variants_cannot_coexist_even_when_the_service_is_bypassed(self, db_session):
        db_session.add(User(username="Admin", password_hash="x"))
        db_session.commit()
        db_session.add(User(username="admin", password_hash="x"))
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

    def test_cyrillic_case_variants_are_duplicates_too(self, db_session):
        db_session.add(User(username="Администратор", password_hash="x"))
        db_session.commit()
        db_session.add(User(username="АДМИНИСТРАТОР", password_hash="x"))
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()


class TestServiceRaces:
    """Две одновременные заявки с одним именем: обе прошли проверку в коде, вторую остановила база — ответ 409, а не 500."""

    @pytest.fixture()
    def blind_lookup(self, monkeypatch):
        monkeypatch.setattr(users_module, "find_user_by_username", lambda session, username: None)

    def test_create_user_race_is_a_409_and_the_session_stays_usable(self, db_session, blind_lookup):
        auth_module.create_user(db_session, username="Alice", password=STRONG_PASSWORD, role="viewer")
        with pytest.raises(HTTPException) as exc_info:
            auth_module.create_user(db_session, username="alice", password=STRONG_PASSWORD, role="viewer")
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == ErrorCode.DUPLICATE_USERNAME
        assert db_session.query(User).count() == 1, "после отката сессия должна работать"

    def test_rename_race_is_a_409_and_keeps_the_old_name(self, db_session, blind_lookup):
        auth_module.create_user(db_session, username="Alice", password=STRONG_PASSWORD, role="viewer")
        bob = auth_module.create_user(db_session, username="Bob", password=STRONG_PASSWORD, role="viewer")
        with pytest.raises(HTTPException) as exc_info:
            auth_module.update_user(db_session, bob, username="ALICE")
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == ErrorCode.DUPLICATE_USERNAME
        assert db_session.get(User, bob.id).username == "Bob"


class TestLookupUsesTheIndexedKey:
    def test_find_user_by_username_filters_in_sql_instead_of_scanning_the_table(self, db_session):
        auth_module.create_user(db_session, username="Alice", password=STRONG_PASSWORD, role="viewer")
        statements: list[str] = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        engine = db_session.get_bind()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            found = users_module.find_user_by_username(db_session, "  ALICE ")
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert found is not None and found.username == "Alice"
        assert any("username_key" in sql and "WHERE" in sql.upper() for sql in statements)

    def test_blank_name_finds_nobody(self, db_session):
        assert users_module.find_user_by_username(db_session, "   ") is None


def _insert_user(engine: sa.engine.Engine, username: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, created_at, updated_at, username, password_hash, role, is_active, failed_attempts) "
                "VALUES (:id, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, :username, 'x', 'viewer', 1, 0)"
            ),
            {"id": f"id-{username}", "username": username},
        )


def _columns(engine: sa.engine.Engine) -> set[str]:
    return {column["name"] for column in sa.inspect(engine).get_columns("users")}


def _revision(engine: sa.engine.Engine) -> str:
    with engine.connect() as connection:
        return connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()


class TestMigration:
    @pytest.fixture()
    def database(self, tmp_path: Path):
        url = f"sqlite:///{tmp_path / 'users.db'}"
        migrate(url, PREVIOUS_REVISION)
        engine = sa.create_engine(url)
        yield url, engine
        engine.dispose()

    def test_existing_users_get_their_key_and_uniqueness_is_enforced(self, database):
        url, engine = database
        _insert_user(engine, "Admin")
        _insert_user(engine, "Иван")
        migrate(url)
        with engine.connect() as connection:
            keys = dict(connection.execute(sa.text("SELECT username, username_key FROM users")).all())
        assert keys == {"Admin": "admin", "Иван": "иван"}
        with pytest.raises(IntegrityError):
            _insert_user(engine, "ADMIN")

    def test_case_duplicates_abort_the_migration_and_leave_the_database_untouched(self, database):
        url, engine = database
        _insert_user(engine, "Admin")
        _insert_user(engine, "admin")
        with pytest.raises(RuntimeError, match="Admin") as exc_info:
            migrate(url)
        assert "admin" in str(exc_info.value)
        assert "username_key" not in _columns(engine)
        assert _revision(engine) == PREVIOUS_REVISION

    def test_an_empty_users_table_migrates(self, database):
        url, engine = database
        migrate(url)
        assert "username_key" in _columns(engine)

    def test_downgrade_removes_the_column_and_keeps_the_users(self, database):
        url, engine = database
        _insert_user(engine, "Admin")
        migrate(url)
        migrate(url, PREVIOUS_REVISION, downgrade=True)
        assert "username_key" not in _columns(engine)
        with engine.connect() as connection:
            assert connection.execute(sa.text("SELECT username FROM users")).scalars().all() == ["Admin"]
