"""Ограничение параллелизма формирования отчётов.

Эндпоинты формирования файлов (регламентный отчёт, приложение к структурной схеме, отчёт журнала аудита, отчёт по шаблону
конструктора) синхронные и работают в общем пуле потоков (по умолчанию ~40). Отчёт строится из почти всего реестра в памяти и
занимает секунды процессора, а запустить его может роль viewer (или любой клиент при выключенной аутентификации): без предела
пара десятков параллельных запросов заняла бы весь пул, и API перестало бы отвечать всем, включая вход.

Тот же приём, что у тяжёлого экспорта диаграмм (api/diagrams._heavy_export_slot) и проверки паролей
(services/auth/passwords.password_hash_slot): лишний запрос сразу получает 503 с Retry-After, а не ждёт в очереди и не
держит поток. Контракт «каждое формирование отчёта идёт через слот» закреплён тестом tests/test_report_limits.py.

Пример: `with report_slot(): cleanup_before_new_report(REPORT_DIR); path = build_report(...)`.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException

from .. import config

# Сколько отчётов формируется одновременно: INFRA_REGISTRY_REPORT_MAX_CONCURRENT (config.Settings.report_max_concurrent), по умолчанию 2.
REPORT_MAX_CONCURRENT = config.settings.report_max_concurrent
REPORT_RETRY_AFTER_SECONDS = 5  # отчёт на реестре в сотни устройств строится секунды: повторить через несколько секунд
_REPORT_SLOTS = threading.BoundedSemaphore(REPORT_MAX_CONCURRENT)


@contextmanager
def report_slot() -> Iterator[None]:
    """Занимает один из слотов формирования отчёта; свободных нет — 503 с Retry-After.

    Слот освобождается всегда, в том числе при исключении внутри блока (например, 422 при ошибке шаблона)."""
    slots = _REPORT_SLOTS  # тот же объект и на release, даже если модульное имя подменили посреди запроса
    if not slots.acquire(blocking=False):
        raise HTTPException(
            503,
            f"Сейчас формируются другие отчёты, повторите через {REPORT_RETRY_AFTER_SECONDS} с.",
            headers={"Retry-After": str(REPORT_RETRY_AFTER_SECONDS)},
        )
    try:
        yield
    finally:
        slots.release()
