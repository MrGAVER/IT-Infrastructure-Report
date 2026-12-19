"""Резервная копия SQLite-БД перед миграцией Alembic — одна реализация для EXE (launcher.py) и Docker (docker-entrypoint.sh).

Часть миграций необратима (удаляет данные, см. docs/docker.md, «Обновление образа»), а DDL в SQLite нетранзакционен: обновление,
оборвавшееся на середине, оставляет базу в промежуточном состоянии, и без копии вернуться к прежней версии нельзя. Поэтому перед
`alembic upgrade head` старой базы создаётся согласованная копия `<имя БД>.pre-<8 символов ревизии>.<ГГГГММДД-ЧЧММСС>.bak`; хранятся
пять последних.

Запуск из командной строки (так точка входа Docker-образа вызывает копирование до миграции):

    python -m app.services.db_backup

Команда берёт адрес БД из app.config (DATABASE_URL или части POSTGRES_*), копирует только SQLite и завершается кодом 1, если копию
сделать не удалось, — тогда `docker-entrypoint.sh` (`set -e`) не доходит до миграции. Для PostgreSQL копию делает оператор средствами
СУБД (pg_dump, профиль `backup` в docker-compose.yml): команда сообщает об этом и ничего не делает. Переменная окружения
INFRA_REGISTRY_SKIP_BACKUP=1 отключает копирование (на свой риск).

Второй вид копий — плановые (``backup_scheduled``, их запускает ``services/backup_scheduler.py`` из lifespan): защита от потери данных
между обновлениями, а не от неудачной миграции. Лежат в отдельном каталоге (по умолчанию ``<каталог данных>/backups``) под именем
``<имя БД>.auto.<ГГГГММДД-ЧЧММСС>.bak``; маски двух видов не пересекаются, и ротация одного вида другой не трогает.
"""

from __future__ import annotations

import calendar
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import contextlib
from contextlib import closing
from pathlib import Path

from sqlalchemy.engine import make_url

from ..constants import BACKUP_MAX_SECONDS, BACKUP_PAGES_PER_STEP, BACKUP_STEP_SLEEP_SECONDS

logger = logging.getLogger(__name__)

BACKUPS_TO_KEEP = 5
AUTO_BACKUPS_TO_KEEP = 7
# Две плановые копии одновременно (перезапуск планировщика из настроек, пока рабочий поток ещё дописывает прежнюю) не должны ни писать в
# один временный файл, ни ротировать друг друга: вторая дожидается первой и видит её копию (база не менялась — копии не будет).
_SCHEDULED_BACKUP_LOCK = threading.Lock()
_TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"
# Недописанный временный файл (процесс убили посреди копирования) старше этого срока ротация удаляет; свежий может быть чужой
# работающей копией.
_STALE_TEMPORARY_SECONDS = 3600
SKIP_BACKUP_ENV = "INFRA_REGISTRY_SKIP_BACKUP"
_SKIP_VALUES = {"1", "true", "yes"}


class MigrationBackupError(RuntimeError):
    """Не удалось создать резервную копию БД перед миграцией: миграцию без копии не начинаем."""


class ScheduledBackupError(RuntimeError):
    """Не удалось создать плановую копию (нет места или прав, копия не прошла проверку целостности). Сообщение — для журнала."""


def backup_skipped_by_environment() -> bool:
    """Оператор осознанно отключил копирование (INFRA_REGISTRY_SKIP_BACKUP = 1/true/yes без учёта регистра); остальные значения не
    отключают."""
    return os.getenv(SKIP_BACKUP_ENV, "").strip().lower() in _SKIP_VALUES


def _backup_pattern(db_path: Path) -> re.Pattern[str]:
    """Маска файлов, которые создаёт и чистит backup_before_migration: `<имя БД>.pre-<8 символов ревизии>.<ГГГГММДД-ЧЧММСС>.bak`.
    Ротация удаляет только такие файлы: чужие `.bak` рядом с базой (в том числе сделанные пользователем) не трогаются."""
    return re.compile(rf"^{re.escape(db_path.stem)}\.pre-[0-9a-z]{{1,8}}\.\d{{8}}-\d{{6}}\.bak$")


def _backup_temporary_pattern(db_path: Path) -> re.Pattern[str]:
    """Маска временных файлов копирования перед миграцией: `<имя БД>.pre-<ревизия>.<метка>.bak.tmp`."""
    return re.compile(rf"^{re.escape(db_path.stem)}\.pre-[0-9a-z]{{1,8}}\.\d{{8}}-\d{{6}}\.bak\.tmp$")


class BackupTooSlowError(sqlite3.OperationalError):
    """Копия не завершилась за отведённое время: источник меняют так активно, что SQLite раз за разом перезапускает копирование."""


def _deadline_check(max_seconds: float):
    """Функция хода копирования для `Connection.backup(progress=…)`: после каждого шага проверяет общий срок. Исключение из неё прерывает
    копирование и уходит наружу — `backup_scheduled` превращает его в ScheduledBackupError, а временный файл удаляет `finally`."""
    deadline = time.monotonic() + max_seconds

    def check(status: int, remaining: int, total: int) -> None:
        if time.monotonic() > deadline:
            raise BackupTooSlowError(f"база меняется слишком активно: копия не завершена за {max_seconds:g} с")

    return check


def _create_private_file(path: Path) -> None:
    """Создаёт пустой временный файл копии с правами `0600` ДО записи в него данных (SQLite открывает пустой файл как новую базу).

    В копиях — хэши паролей и весь журнал аудита: права, выставленные уже после записи (или унаследованные от umask, как `0644`),
    оставляли бы окно, когда данные читаемы другим пользователям. Оставшийся от оборванной копии файл с тем же именем заменяется.
    На Windows режим игнорируется (доступ там задаёт ACL каталога) — это безвредно."""
    path.unlink(missing_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))


def _utc_timestamp() -> str:
    """Метка плановой копии — UTC: по ней считается срок следующей копии, а местное время неоднозначно (час повторяется при переводе часов
    осенью) и «плывёт» при смене часового пояса компьютера (ноутбук в командировке)."""
    return time.strftime(_TIMESTAMP_FORMAT, time.gmtime())


def _timestamp() -> str:
    return time.strftime(_TIMESTAMP_FORMAT)


def _database_state(connection: sqlite3.Connection) -> tuple[bool, set[str]]:
    """(есть ли в БД пользовательские таблицы, текущие ревизии alembic). Пустая БД и БД без alembic_version — пустой набор ревизий."""
    tables = {
        row[0]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'")
    }
    revisions: set[str] = set()
    if "alembic_version" in tables:
        revisions = {row[0] for row in connection.execute("SELECT version_num FROM alembic_version") if row[0]}
    return bool(tables - {"alembic_version"}), revisions


def _matching_backups(directory: Path, pattern: re.Pattern[str]) -> list[Path]:
    """Файлы каталога по маске, от новых к старым (по метке времени в имени). Нет каталога — пусто."""
    if not directory.is_dir():
        return []
    found = (p for p in directory.iterdir() if pattern.match(p.name) and p.is_file())
    return sorted(found, key=lambda p: p.name.split(".")[-2], reverse=True)


def _remove_old(backups: list[Path], keep: int) -> None:
    for stale in backups[keep:]:
        try:
            stale.unlink()
        except OSError as exc:
            logger.warning("Не удалось удалить старую резервную копию %s: %s", stale, exc)


def _remove_stale_temporaries(directory: Path, pattern: re.Pattern[str]) -> None:
    """Удаляет недописанные временные файлы копирования по маске, старше _STALE_TEMPORARY_SECONDS (процесс убили посреди копирования).
    Свежий временный файл может быть чужой работающей копией — его не трогаем. Сбой с одним файлом не прерывает очистку остальных."""
    for temporary in directory.iterdir():
        if not pattern.match(temporary.name):
            continue
        try:
            if time.time() - temporary.stat().st_mtime > _STALE_TEMPORARY_SECONDS:
                temporary.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Не удалось удалить брошенный временный файл копии %s: %s", temporary, exc)


def _rotate_backups(db_path: Path, keep: int = BACKUPS_TO_KEEP) -> None:
    """Оставляет `keep` самых новых копий этой БД (по метке времени в имени), остальные удаляет; только файлы по маске. Заодно убирает давно
    брошенные временные файлы `.bak.tmp` (обрыв процесса посреди копирования; раньше их не чистил никто).

    Копия к этому моменту уже создана, поэтому сбой очистки (каталог нечитаем, файл занят) — предупреждение в журнале,
    а не ошибка копирования."""
    try:
        _remove_old(_matching_backups(db_path.parent, _backup_pattern(db_path)), keep)
        _remove_stale_temporaries(db_path.parent, _backup_temporary_pattern(db_path))
    except OSError:
        logger.warning("Копия создана, но старые копии убрать не удалось (каталог %s)", db_path.parent, exc_info=True)


def backup_before_migration(db_path: Path, cfg) -> Path | None:
    """Резервная копия SQLite-БД перед миграцией; возвращает путь копии или None, если копия не нужна.

    Нужна, только если файл существует, в нём есть таблицы данных и его ревизия alembic не равна head (БД, уже
    актуальная или только что созданная, не копируется — иначе каждый запуск плодил бы копии). Миграции необратимы
    (часть удаляет данные, DDL в SQLite нетранзакционен): пользователь, обновивший EXE (или образ) и получивший ошибку миграции,
    иначе не смог бы вернуться к прежней версии.

    Копия делается API `sqlite3.Connection.backup`, а не копированием файла: она согласована, даже если БД кем-то открыта.
    Сначала пишется во временный файл и переименовывается в `.bak` — оборванная копия не выглядит готовой. Хранится не
    более BACKUPS_TO_KEEP последних копий (включая новую). При сбое — MigrationBackupError (миграция не запускается).

    Пример:
        backup = backup_before_migration(data_dir() / DB_FILENAME, cfg)   # -> .../infra_registry.pre-3a7c1e5d.20261024-093000.bak
    """
    from alembic.script import ScriptDirectory

    if not db_path.is_file() or db_path.stat().st_size == 0:
        return None
    heads = set(ScriptDirectory.from_config(cfg).get_heads())
    target = db_path.with_name(f"{db_path.stem}.pre-{min(heads)[:8]}.{_timestamp()}.bak")
    temporary = target.with_name(target.name + ".tmp")
    try:
        with closing(sqlite3.connect(db_path)) as source:
            has_data, current = _database_state(source)
            if not has_data or current == heads:
                return None
            _create_private_file(temporary)
            with closing(sqlite3.connect(temporary)) as destination:
                source.backup(destination)
        os.replace(temporary, target)
    except (OSError, sqlite3.Error) as exc:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        raise MigrationBackupError(f"не удалось создать резервную копию базы {db_path} в {target.parent}: {exc}") from exc
    _rotate_backups(db_path)
    return target


def _auto_backup_pattern(db_path: Path) -> re.Pattern[str]:
    """Маска плановых копий: `<имя БД>.auto.<ГГГГММДД-ЧЧММСС>.bak` (отличается от `.pre-…` копий перед миграцией)."""
    return re.compile(rf"^{re.escape(db_path.stem)}\.auto\.\d{{8}}-\d{{6}}\.bak$")


def auto_backup_time(backup: Path) -> float | None:
    """Время создания плановой копии (секунды с эпохи) — по метке в имени: время изменения файла несёт состояние БД, а не момент копирования
    (см. backup_scheduled). None — имя подходит под маску («8 цифр, дефис, 6 цифр»), но датой не является (`99999999-999999`):
    это посторонний файл, а не плановая копия."""
    try:
        return calendar.timegm(time.strptime(backup.name.split(".")[-2], _TIMESTAMP_FORMAT))  # метка — UTC, без неоднозначности
    except (ValueError, OverflowError):
        return None


def _auto_backups(db_path: Path, backup_dir: Path) -> list[Path]:
    """Плановые копии этой БД от новых к старым: файлы по маске, метка которых — настоящая дата. Посторонний файл с похожим именем не копия:
    он не считается последней копией и не вытесняет настоящие при ротации (и ротация его не удаляет)."""
    return [b for b in _matching_backups(backup_dir, _auto_backup_pattern(db_path)) if auto_backup_time(b) is not None]


def latest_auto_backup(db_path: Path, backup_dir: Path) -> Path | None:
    """Самая новая плановая копия этой БД в каталоге или None."""
    backups = _auto_backups(db_path, backup_dir)
    return backups[0] if backups else None


def _rotate_auto_backups(db_path: Path, backup_dir: Path, keep: int) -> None:
    """Оставляет `keep` самых новых плановых копий; удаляет только файлы по маске и давно брошенные временные файлы копирования."""
    _remove_old(_auto_backups(db_path, backup_dir), keep)
    _remove_stale_temporaries(backup_dir, re.compile(rf"^{re.escape(db_path.stem)}\.auto\.\d{{8}}-\d{{6}}\.bak\.tmp$"))


def backup_scheduled(db_path: Path, backup_dir: Path, keep: int = AUTO_BACKUPS_TO_KEEP) -> Path | None:
    """Плановая согласованная копия SQLite-БД в `backup_dir`; возвращает путь копии или None, если база не менялась с прошлой копии.

    Защита от потери данных между обновлениями (копия перед миграцией делается отдельно, см. backup_before_migration): сбой диска, ошибочное
    массовое удаление, вредоносная правка. Копия делается API `sqlite3.Connection.backup` — согласована, даже если базу кто-то пишет;
    пишется во временный файл, проходит `PRAGMA quick_check` и только потом переименовывается в `.bak`: готовой выглядит лишь проверенная
    копия, а негодность обнаруживается сразу, а не при восстановлении. Копия, не прошедшая проверку, удаляется, и поднимается
    ScheduledBackupError.

    Неизменённую базу не копируем: сравнивается время изменения файла БД с временем изменения последней копии. Копии выставляется время
    изменения БД, замеренное ДО начала копирования: правка, попавшая в базу во время копирования, делает базу «новее» копии и попадёт в
    следующую. Хранится не более `keep` последних плановых копий (включая новую); чужие файлы в каталоге не затрагиваются. Каталог
    создаётся при необходимости (на POSIX — с правами только владельца: в копии хэши паролей и весь журнал аудита).

    Пример:
        backup = backup_scheduled(db_file, db_file.parent / "backups")   # -> .../backups/infra_registry.auto.20261124-030000.bak
    """
    if keep < 1:
        raise ValueError(f"keep: нужно хранить не менее одной копии, получено {keep}")
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return None
    try:
        with _SCHEDULED_BACKUP_LOCK:
            backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            database_mtime_ns = db_path.stat().st_mtime_ns
            latest = latest_auto_backup(db_path, backup_dir)
            if latest is not None and latest.stat().st_mtime_ns >= database_mtime_ns:
                return None
            target = backup_dir / f"{db_path.stem}.auto.{_utc_timestamp()}.bak"
            temporary = target.with_name(target.name + ".tmp")
            try:
                _create_private_file(temporary)
                with closing(sqlite3.connect(db_path)) as source, closing(sqlite3.connect(temporary)) as destination:
                    source.backup(
                        destination,
                        pages=BACKUP_PAGES_PER_STEP,
                        sleep=BACKUP_STEP_SLEEP_SECONDS,
                        progress=_deadline_check(BACKUP_MAX_SECONDS),
                    )
                    verdict = destination.execute("PRAGMA quick_check").fetchone()
                    if verdict is None or verdict[0] != "ok":
                        raise sqlite3.DatabaseError(f"копия не прошла PRAGMA quick_check: {verdict[0] if verdict else 'нет ответа'}")
                os.utime(temporary, ns=(database_mtime_ns, database_mtime_ns))
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
            try:
                _rotate_auto_backups(db_path, backup_dir, keep)
            except OSError:
                # Копия создана и проверена: сбой очистки старых (занят антивирусом, исчез между iterdir и stat) — предупреждение,
                # а не «копия не создана».
                logger.warning("Плановая копия создана, но старые копии убрать не удалось (каталог %s)", backup_dir, exc_info=True)
    except (OSError, sqlite3.Error) as exc:
        raise ScheduledBackupError(f"не удалось создать плановую копию базы {db_path} в {backup_dir}: {exc}") from exc
    return target


def sqlite_database_path(database_url: str) -> Path | None:
    """Путь к файлу БД, если адрес указывает на файловую SQLite; для PostgreSQL, `:memory:` и URI-имён (`file:...`) — None.

    Относительный путь остаётся относительным к рабочему каталогу процесса — так его разрешает и сам SQLAlchemy.
    """
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        return None
    database = url.database
    if not database or database == ":memory:" or database.startswith("file:"):
        return None
    return Path(database)


def _alembic_config():
    """Конфигурация Alembic для чтения head-ревизий. Рядом с пакетом `app` лежат `alembic.ini` и `alembic/`: в исходниках это backend/,
    в Docker-образе — /app (COPY backend/alembic.ini и backend/alembic в Dockerfile)."""
    from alembic.config import Config

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    return cfg


def main() -> int:
    """Точка входа `python -m app.services.db_backup`: 0 — копия не нужна или сделана, 1 — копию сделать не удалось (миграцию не
    начинать)."""
    if backup_skipped_by_environment():
        print(f"Резервная копия базы пропущена: {SKIP_BACKUP_ENV} задана.")
        return 0
    from .. import config

    db_path = sqlite_database_path(config.settings.database_url)
    if db_path is None:
        print(
            "Резервная копия перед миграцией: база не SQLite — копию делает оператор средствами СУБД (docs/docker.md, «Обновление образа»)."
        )
        return 0
    try:
        backup = backup_before_migration(db_path, _alembic_config())
    except MigrationBackupError as exc:
        print(
            f"ОШИБКА: {exc}\nОсвободите место в томе данных и проверьте права на запись. База не изменена. Запуск без "
            f"резервной копии (на свой риск): переменная окружения {SKIP_BACKUP_ENV}=1.",
            file=sys.stderr,
        )
        return 1
    if backup is not None:
        print(f"Резервная копия базы перед обновлением: {backup}")
    return 0


def configure_output() -> None:
    """Сообщения команды русские и не должны ронять её, когда вывод перенаправлен (файл, канал, служба, CI).

    Если stdout/stderr — не консоль, Python на Windows берёт ANSI-кодировку системы; на английской Windows это cp1252, и первый же `print` с
    кириллицей падает с UnicodeEncodeError (код 1: миграция не стартует из-за сообщения, а не из-за ошибки копии). Для файла и
    канала включаем UTF-8; у консоли кодировку не трогаем, но непредставимое заменяется, а не поднимает исключение. Тот же приём —
    `configure_stdio()` в
    launcher.py (там он выполняется до того, как в sys.path попадёт каталог `backend`, поэтому импортировать его отсюда нельзя).
    Вызывается только из точки входа процесса, а не из `main()`: тесты вызывают `main()` в процессе pytest и не должны менять его
    потоки."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None or not hasattr(stream, "reconfigure"):
            continue
        if stream.isatty():
            stream.reconfigure(errors="replace")
        else:
            stream.reconfigure(encoding="utf-8", errors="replace")


if __name__ == "__main__":
    configure_output()
    sys.exit(main())
