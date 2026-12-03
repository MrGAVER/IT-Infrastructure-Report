"""Код-ревью main 2026-12-02, п. 7: каждая операция PBKDF2 идёт через общий слот password_hash_slot.

Раньше слот защищал только вход (login.py), а смена собственного пароля, создание пользователя и смена пароля
администратором считали PBKDF2 напрямую: viewer мог в цикле менять пароль «туда-обратно» и занимать пул потоков.

Запуск: pytest backend/tests/test_password_hash_slot_shared.py -v
"""

from __future__ import annotations

import ast
import threading
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.models import User
from app.services import auth as auth_module
from app.services.auth import passwords as passwords_module

APP_DIR = Path(__file__).resolve().parent.parent / "app"
OLD_PASSWORD = "Old-passw0rd!"
NEW_PASSWORD = "New-passw0rd!"


@pytest.fixture()
def occupy_slots(monkeypatch):
    """Возвращает функцию, занимающую все слоты: после неё любая попытка посчитать PBKDF2 отклоняется с 503."""

    def occupy() -> None:
        slots = threading.BoundedSemaphore(1)
        assert slots.acquire(blocking=False)
        monkeypatch.setattr(passwords_module, "_HASH_SLOTS", slots)

    return occupy


def _make_user(db_session) -> User:
    return auth_module.create_user(db_session, username="alice", password=OLD_PASSWORD, role="viewer")


def _assert_busy(exc_info) -> None:
    assert exc_info.value.status_code == 503
    assert exc_info.value.headers["Retry-After"] == "2"


class TestEveryPbkdf2OperationUsesTheSlot:
    def test_change_own_password_is_rejected_when_slots_are_busy(self, db_session, occupy_slots):
        user = _make_user(db_session)
        occupy_slots()
        old_hash = user.password_hash
        with pytest.raises(HTTPException) as exc_info:
            auth_module.change_own_password(db_session, user, current_password=OLD_PASSWORD, new_password=NEW_PASSWORD)
        _assert_busy(exc_info)
        db_session.refresh(user)
        assert user.password_hash == old_hash
        assert user.failed_attempts == 0, "отказ по занятым слотам — не неудачная попытка ввода пароля"

    def test_create_user_is_rejected_when_slots_are_busy(self, db_session, occupy_slots):
        occupy_slots()
        with pytest.raises(HTTPException) as exc_info:
            auth_module.create_user(db_session, username="bob", password=OLD_PASSWORD, role="viewer")
        _assert_busy(exc_info)
        assert db_session.query(User).filter(User.username == "bob").count() == 0

    def test_admin_password_reset_is_rejected_when_slots_are_busy(self, db_session, occupy_slots):
        user = _make_user(db_session)
        occupy_slots()
        old_hash = user.password_hash
        with pytest.raises(HTTPException) as exc_info:
            auth_module.update_user(db_session, user, password=NEW_PASSWORD)
        _assert_busy(exc_info)
        db_session.refresh(user)
        assert user.password_hash == old_hash

    def test_slots_are_released_after_the_operations(self, db_session):
        """Утечка слота на любом пути через пару вызовов вернула бы 503 всем."""
        user = _make_user(db_session)
        for i in range(passwords_module.HASH_SLOT_COUNT + 2):
            current, new = (OLD_PASSWORD, NEW_PASSWORD) if i % 2 == 0 else (NEW_PASSWORD, OLD_PASSWORD)
            auth_module.change_own_password(db_session, user, current_password=current, new_password=new)
            with pytest.raises(HTTPException):  # неверный текущий пароль — 422, слот всё равно освобождается
                auth_module.change_own_password(db_session, user, current_password="wrong-passw0rd", new_password="Other-passw0rd!")
            db_session.refresh(user)
            user.failed_attempts, user.locked_until = 0, None
            db_session.commit()


def _pbkdf2_calls_outside_slot(path: Path) -> list[int]:
    """Номера строк вызовов hash_password/verify_password, не вложенных в «with password_hash_slot()»."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parents: dict[ast.AST, ast.AST] = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def in_slot(node: ast.AST) -> bool:
        while node in parents:
            node = parents[node]
            if isinstance(node, ast.With) and any(
                isinstance(item.context_expr, ast.Call) and getattr(item.context_expr.func, "id", "") == "password_hash_slot"
                for item in node.items
            ):
                return True
        return False

    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"hash_password", "verify_password"} and not in_slot(node)
    ]


def test_contract_no_pbkdf2_call_outside_the_slot():
    """Новая операция с паролем без слота сломает этот тест, а не защиту пула потоков (по образцу HEAVY_EXPORT_FORMATS)."""
    offenders = {
        str(path.relative_to(APP_DIR)): lines
        for path in APP_DIR.rglob("*.py")
        if path.name != "passwords.py" and (lines := _pbkdf2_calls_outside_slot(path))
    }
    assert offenders == {}
