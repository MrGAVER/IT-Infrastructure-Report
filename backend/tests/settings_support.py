"""Подмена `config.settings` на время блока кода — для тестовых помощников, у которых нет доступа к фикстуре `override_settings`.

`with settings_override(database_url="sqlite:///x.db"): ...` — `config.settings` заменяется копией с изменёнными полями и
возвращается на место при выходе, в том числе при исключении. Модули читают `config.settings.<поле>` в момент вызова, поэтому
подмена видна alembic/env.py, db_backup и остальным потребителям настроек (код-ревью 2026-12-02, п. 15).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from app import config


@contextmanager
def settings_override(**changes: Any) -> Iterator[None]:
    original = config.settings
    config.settings = dataclasses.replace(original, **changes)
    try:
        yield
    finally:
        config.settings = original
