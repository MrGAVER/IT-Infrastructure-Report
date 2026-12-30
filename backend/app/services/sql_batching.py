"""Порции для ``IN (…)``: у SQLite и psycopg число параметров одного запроса ограничено.

Пример: ``for chunk in chunked(ids): session.execute(select(table).where(table.c.id.in_(chunk)))``
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import TypeVar

T = TypeVar("T")
IN_CHUNK_SIZE = 500  # старые SQLite принимают не больше 999 параметров


def chunked(items: Sequence[T]) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), IN_CHUNK_SIZE):
        yield items[start : start + IN_CHUNK_SIZE]
