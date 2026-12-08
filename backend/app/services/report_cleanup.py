"""Очистка каталога сгенерированных отчётов: по возрасту и по количеству файлов.

Отчёт создаётся по запросу пользователя и нужен, пока его скачивают; каталог REPORT_DIR раньше не
чистился никогда и рос бесконечно. Очистка ленивая — вызывается при формировании
нового отчёта, без фонового планировщика (его в приложении нет, а для EXE-режима он был бы лишним).

Два правила, оба касаются только файлов отчётов (.xlsx/.docx) — в корне каталога и в подкаталоге audit/ с отчётами журнала аудита,
остальное не трогается:

* возраст — файлы старше `INFRA_REGISTRY_REPORT_RETENTION_DAYS` (по умолчанию 30 дней) удаляются (в корне и в audit/);
* количество — в каждой из двух групп (корень и audit/) остаются не более `INFRA_REGISTRY_REPORT_MAX_FILES` (по умолчанию 200)
  самых новых файлов, остальные удаляются независимо от возраста: отчёт может сформировать роль viewer (или любой клиент при
  выключенной аутентификации), и без квоты цикл запросов заполнил бы диск, а срок хранения этому не мешает. Группы считаются
  раздельно: общая квота позволяла потоку обычных отчётов viewer вытеснить только что созданный администратором отчёт аудита
  (ссылка на скачивание отвечала 404). Цена — диск ограничен двумя квотами, а не одной.

Эндпоинты вызывают `cleanup_before_new_report`: квота проверяется при каждом запросе (достаточно перечислить имена файлов,
каталог ограничен квотой), а проход по возрасту, которому нужен `stat` каждого файла, — не чаще раза в минуту.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from .. import config
from ..config import AUDIT_REPORT_SUBDIR

logger = logging.getLogger(__name__)

REPORT_SUFFIXES = frozenset({".xlsx", ".docx"})
AGE_SCAN_INTERVAL_SECONDS = 60

_clock = time.monotonic  # подменяется в тестах
_last_age_scan: dict[str, float] = {}
_scan_lock = threading.Lock()


ROOT_GROUP = "root"
AUDIT_GROUP = "audit"


def _is_report(path: Path) -> bool:
    return path.suffix.lower() in REPORT_SUFFIXES and path.is_file()


def _report_groups(report_dir: Path) -> dict[str, list[Path]]:
    """Файлы отчётов по группам квоты: корень каталога и подкаталог отчётов аудита (возраст считается по обеим группам,
    квота — по каждой отдельно). Прочие подкаталоги и сам `audit/` не трогаются."""
    groups = {ROOT_GROUP: [path for path in report_dir.iterdir() if _is_report(path)], AUDIT_GROUP: []}
    audit_dir = report_dir / AUDIT_REPORT_SUBDIR
    if audit_dir.is_dir():
        groups[AUDIT_GROUP] = [path for path in audit_dir.iterdir() if _is_report(path)]
    return groups


def _remove(path: Path) -> bool:
    """Удаляет файл отчёта; True — удалён. Файл, который успел удалить параллельный запрос, — не ошибка; занятый другим
    процессом или без прав — предупреждение в журнал: очистка не должна ломать формирование отчёта."""
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("Не удалось удалить отчёт %s: %s", path.name, exc)
        return False


def _modified(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:  # файл исчез между перечислением и stat
        return None


def _clean_group(files: list[Path], threshold: float | None, quota: int | None) -> int:
    """Очистка одной группы файлов: сначала по возрасту (threshold — метка времени или None), затем самые старые сверх quota."""
    removed = 0
    survivors: list[tuple[float, str, Path]] = []
    # Время изменения нужно проходу по возрасту всегда, а квоте — только когда файлов больше предела.
    need_times = threshold is not None or (quota is not None and len(files) > quota)
    for path in files:
        modified = _modified(path) if need_times else 0.0
        if modified is None:
            continue
        if threshold is not None and modified < threshold:
            removed += _remove(path)
        else:
            survivors.append((modified, path.name, path))
    if quota is not None and len(survivors) > quota:
        survivors.sort(key=lambda item: (item[0], item[1]))
        for _, _, path in survivors[: len(survivors) - quota]:
            removed += _remove(path)
    return removed


def cleanup_old_reports(
    report_dir: Path,
    max_age_days: int | None = None,
    max_files: int | None = None,
    *,
    keep_free: int = 0,
    keep_free_group: str = ROOT_GROUP,
) -> int:
    """Удаляет файлы отчётов старше max_age_days дней, затем самые старые сверх max_files в каждой группе; возвращает число удалённых.

    Группы квоты — корень каталога и подкаталог audit/ (ROOT_GROUP, AUDIT_GROUP): квота считается в каждой отдельно.
    max_age_days <= 0 отключает очистку по возрасту, max_files <= 0 — по количеству (независимо друг от друга). Отсутствующий
    каталог — не ошибка. keep_free оставляет место под новые файлы в группе keep_free_group: при keep_free=1 в ней остаётся
    не более max_files - 1 файлов, и после создания одного отчёта квота соблюдена; другая группа место не освобождает.
    Порядок «самые старые» — по времени изменения, при равенстве — по имени.

    Пример вызова:
        cleanup_old_reports(REPORT_DIR)                                # сроки из настроек
        cleanup_old_reports(REPORT_DIR, max_age_days=7, max_files=50)
        cleanup_old_reports(REPORT_DIR, keep_free=1)                   # перед созданием отчёта в корне
        cleanup_old_reports(REPORT_DIR, keep_free=1, keep_free_group=AUDIT_GROUP)  # перед отчётом аудита
    """
    # Не заданные явно пределы берутся из настроек в момент вызова, а не при импорте модуля (config.settings — единственный источник).
    max_age_days = config.settings.report_retention_days if max_age_days is None else max_age_days
    max_files = config.settings.report_max_files if max_files is None else max_files
    if (max_age_days <= 0 and max_files <= 0) or not report_dir.is_dir():
        return 0
    threshold = time.time() - max_age_days * 86400 if max_age_days > 0 else None
    removed = 0
    for group, files in _report_groups(report_dir).items():
        quota = max(max_files - (keep_free if group == keep_free_group else 0), 0) if max_files > 0 else None
        removed += _clean_group(files, threshold, quota)
    return removed


def cleanup_before_new_report(report_dir: Path, *, audit: bool = False) -> int:
    """Очистка перед созданием отчёта (вызывается эндпоинтами формирования): квота — всегда, возраст — не чаще раза в минуту
    на каталог. Освобождает место под один новый файл в той группе, куда он попадёт (audit=True — отчёт аудита в audit/,
    иначе корень), так что после создания в ней не больше REPORT_MAX_FILES файлов. Лимиты читаются при вызове из настроек
    модуля (их подменяют тесты)."""
    key = str(report_dir)
    now = _clock()
    with _scan_lock:
        due = key not in _last_age_scan or now - _last_age_scan[key] >= AGE_SCAN_INTERVAL_SECONDS
        if due:
            _last_age_scan[key] = now
    return cleanup_old_reports(
        report_dir,
        max_age_days=config.settings.report_retention_days if due else 0,
        max_files=config.settings.report_max_files,
        keep_free=1,
        keep_free_group=AUDIT_GROUP if audit else ROOT_GROUP,
    )
