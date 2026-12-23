"""Код-ревью 2.166.1, пп. 10–11: контекст сборки Docker, права ручной копии БД и предупреждение о нескольких воркерах.

Запуск: pytest backend/tests/test_review_2166_docker_and_workers.py -v
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
import yaml

from app.startup_checks import warn_if_multiple_workers

ROOT = Path(__file__).resolve().parents[2]


def _dockerignore_lines() -> list[str]:
    return [line.strip() for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.parametrize("pattern", [".env", ".env.*", "backups/", "*.dump"])
def test_secrets_and_dumps_are_not_sent_to_the_docker_daemon(pattern):
    assert pattern in _dockerignore_lines()


def test_the_env_example_stays_in_the_build_context():
    lines = _dockerignore_lines()
    assert "!.env.example" in lines
    assert lines.index("!.env.example") > lines.index(".env.*")  # исключение действует только после общего правила


@pytest.mark.parametrize("service", ["db-backup", "db-backup-scheduled"])
def test_every_backup_service_writes_dumps_readable_only_by_the_owner(service):
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    script = "\n".join(compose["services"][service]["command"])
    assert "umask 077" in script
    assert script.index("umask 077") < script.index("pg_dump")  # маска задана до того, как создан первый файл дампа


def _worker_warnings(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]


@pytest.mark.parametrize("variable", ["WEB_CONCURRENCY", "UVICORN_WORKERS"])
def test_several_workers_produce_a_warning(monkeypatch, caplog, variable):
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.delenv("UVICORN_WORKERS", raising=False)
    monkeypatch.setenv(variable, "4")
    with caplog.at_level(logging.WARNING):
        warn_if_multiple_workers()
    messages = _worker_warnings(caplog)
    assert len(messages) == 1
    assert variable in messages[0] and "4" in messages[0]


@pytest.mark.parametrize("value", ["1", "0", "", "abc", "-3", " "])
def test_one_worker_or_a_meaningless_value_is_silent(monkeypatch, caplog, value):
    monkeypatch.delenv("UVICORN_WORKERS", raising=False)
    monkeypatch.setenv("WEB_CONCURRENCY", value)
    with caplog.at_level(logging.WARNING):
        warn_if_multiple_workers()
    assert _worker_warnings(caplog) == []


def test_unset_variables_are_silent(monkeypatch, caplog):
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    monkeypatch.delenv("UVICORN_WORKERS", raising=False)
    with caplog.at_level(logging.WARNING):
        warn_if_multiple_workers()
    assert _worker_warnings(caplog) == []
