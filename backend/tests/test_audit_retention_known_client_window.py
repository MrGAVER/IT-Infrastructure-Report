"""Срок хранения журнала аудита короче окна «знакомого адреса» — предупреждение, а не молчаливое сжатие окна.

Знакомым считается адрес, с которого пользователь входил за `auth_known_client_days` (30) дней, и это берётся из записей `LOGIN` журнала.
Срок хранения 7 дней удалил бы записи раньше, и окно молча стало бы 7 днями: владелец со «знакомого» адреса снова упирался бы в 423.
Теперь настройки аудита отдают `known_client_days` и `shortens_known_client_window`, сохранение и старт пишут предупреждение в журнал
сервера. Запуск: pytest backend/tests/test_audit_retention_known_client_window.py -v
"""

from __future__ import annotations

import logging

import pytest
from app import db as app_db
from app.services.audit_retention import (
    known_client_window_days,
    retention_shorter_than_known_client_window,
    warn_if_retention_shortens_known_client_window,
)

API = "/api/v1/audit-log/settings"
LOGGER = "app.services.audit_retention"


@pytest.fixture()
def own_session_factory(db_session, monkeypatch):
    """Проверка при старте открывает свою сессию через app.db.SessionLocal: направляем её в ту же тестовую БД, что и db_session."""
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setattr(app_db, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False, expire_on_commit=False))


@pytest.mark.parametrize(
    ("retention", "window", "bypass", "expected"),
    [
        (7, 30, True, True),
        (29, 30, True, True),
        (30, 30, True, False),  # ровно окно — записи нужного возраста ещё есть
        (90, 30, True, False),
        (0, 30, True, False),  # 0 — не удалять
        (7, 30, False, False),  # исключение выключено: окно не нужно
        (7, 0, True, False),  # окно 0 дней: сравнивать нечего
    ],
)
def test_the_shorter_than_window_rule(override_settings, retention, window, bypass, expected):
    override_settings(auth_known_client_days=window, auth_lockout_known_client_bypass=bypass)
    assert retention_shorter_than_known_client_window(retention) is expected


def test_window_days_is_none_when_the_bypass_is_off(override_settings):
    override_settings(auth_known_client_days=30, auth_lockout_known_client_bypass=True)
    assert known_client_window_days() == 30
    override_settings(auth_lockout_known_client_bypass=False)
    assert known_client_window_days() is None


def test_get_settings_reports_the_window_and_the_flag(client, override_settings):
    override_settings(auth_known_client_days=30, auth_lockout_known_client_bypass=True)
    body = client.get(API).json()
    assert body["known_client_days"] == 30
    assert body["shortens_known_client_window"] is False


def test_saving_a_short_retention_sets_the_flag_and_logs_a_warning(client, override_settings, caplog):
    override_settings(auth_known_client_days=30, auth_lockout_known_client_bypass=True)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        body = client.put(API, json={"retention_days": 7}).json()
    assert body["retention_days"] == 7
    assert body["shortens_known_client_window"] is True
    assert any("знаком" in record.getMessage() and "7" in record.getMessage() for record in caplog.records)


def test_saving_a_long_retention_or_zero_gives_no_flag_and_no_warning(client, override_settings, caplog):
    override_settings(auth_known_client_days=30, auth_lockout_known_client_bypass=True)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        for days in (90, 0):
            assert client.put(API, json={"retention_days": days}).json()["shortens_known_client_window"] is False
    assert not [record for record in caplog.records if "знаком" in record.getMessage()]


def test_with_the_bypass_off_a_short_retention_is_fine(client, override_settings):
    override_settings(auth_known_client_days=30, auth_lockout_known_client_bypass=False)
    body = client.put(API, json={"retention_days": 7}).json()
    assert body["known_client_days"] is None and body["shortens_known_client_window"] is False


def test_the_startup_check_warns_about_the_stored_retention(db_session, own_session_factory, override_settings, caplog):
    from app.services.audit_retention import update_retention

    override_settings(auth_known_client_days=30, auth_lockout_known_client_bypass=True)
    update_retention(db_session, 7)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        warn_if_retention_shortens_known_client_window()
    assert any("знаком" in record.getMessage() for record in caplog.records)


def test_the_startup_check_is_silent_when_the_retention_is_long_enough(db_session, own_session_factory, override_settings, caplog):
    from app.services.audit_retention import update_retention

    override_settings(auth_known_client_days=30, auth_lockout_known_client_bypass=True)
    update_retention(db_session, 365)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        warn_if_retention_shortens_known_client_window()
    assert not [record for record in caplog.records if "знаком" in record.getMessage()]
