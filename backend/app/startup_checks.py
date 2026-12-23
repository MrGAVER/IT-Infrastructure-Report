"""Предупреждения о небезопасной или неподходящей конфигурации, которые сервер пишет в журнал при старте.

Ни одна проверка запуск не блокирует: существующие установки должны продолжать работать, администратору только сообщают, что и где
поправить. Каждая проверка — отдельная функция без обращения к БД (``auth_enabled`` передаёт вызывающий), поэтому проверяется без импорта
всего приложения (tests/test_startup_warnings.py и соседние). Новая проверка — новая функция здесь и строка в ``run_startup_checks``;
композиционный корень (main.py) для этого не меняется.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence

from sqlalchemy.engine import make_url

from . import config
from .config import MIN_DB_PASSWORD_LENGTH, MIN_SETUP_TOKEN_LENGTH, weak_db_password, weak_setup_token
from .services.network_access import IPNetwork, has_remote_clients

logger = logging.getLogger(__name__)


def run_startup_checks(auth_enabled: bool, client_networks: Sequence[IPNetwork]) -> None:
    """Все проверки конфигурации при старте: ``auth_enabled`` — включена ли аутентификация, ``client_networks`` — разобранный
    INFRA_REGISTRY_ALLOWED_CLIENTS."""
    warn_if_insecure_server_config(auth_enabled)
    warn_if_remote_access_without_auth(auth_enabled, client_networks)
    warn_if_host_check_disabled(auth_enabled)
    warn_if_weak_secrets()
    warn_if_multiple_workers()


def warn_if_weak_secrets() -> None:
    """Токен первичной настройки или пароль БД — заглушка из .env.example либо слишком короткое значение.

    docker-compose.yml требует лишь непустое значение, поэтому скопированный и не отредактированный .env запускается. Слабый токен
    сервер не принимает (services/auth/guards.require_setup_access): он приравнен к незаданному, и первичная
    настройка остаётся только за прямым localhost. Запуск НЕ блокируется (существующие установки должны продолжать работать) —
    пишется предупреждение; само значение в журнал не попадает, называется лишь переменная."""
    if weak_setup_token(config.settings.setup_token):
        logger.warning(
            "INFRA_REGISTRY_SETUP_TOKEN совпадает с заглушкой из .env.example или короче %d символов, поэтому сервер его не принимает: "
            "такое значение известно всем, и с ним первичная настройка аутентификации была бы открыта любому, кто достаёт до порта. "
            "Пока токен не заменён, она доступна только прямым соединением с localhost (в Docker — недоступна). Замените токен на "
            "длинную случайную строку, например: openssl rand -hex 24",
            MIN_SETUP_TOKEN_LENGTH,
        )
    if weak_db_password(make_url(config.settings.database_url).password or ""):  # у SQLite пароля нет — пустая строка слабой не считается
        logger.warning(
            "Пароль базы данных (POSTGRES_PASSWORD или пароль в DATABASE_URL) совпадает с заглушкой из .env.example или "
            "короче %d символов. Замените его на свой пароль.",
            MIN_DB_PASSWORD_LENGTH,
        )


# Переменные окружения, которыми число воркеров задаётся без ключа командной строки: WEB_CONCURRENCY читает gunicorn и uvicorn,
# UVICORN_WORKERS — только uvicorn. Ключ `--workers N` приложение со своей стороны увидеть не может.
_WORKER_COUNT_VARIABLES = ("WEB_CONCURRENCY", "UVICORN_WORKERS")


def warn_if_multiple_workers() -> None:
    """Задано больше одного воркера — а приложение рассчитано на один процесс.

    Троттлинг входа и токена установки, кэш флага аутентификации, кэш графа диаграмм и ревизия реестра живут в памяти процесса
    (docs/known-limitations.md). При нескольких воркерах лимиты перебора умножаются на их число, а кэш одного воркера не узнаёт об
    изменениях, сделанных через другой. Запуск не блокируется — пишется предупреждение с именем переменной."""
    for name in _WORKER_COUNT_VARIABLES:
        raw = os.environ.get(name, "").strip()
        if raw.isdecimal() and int(raw) > 1:
            logger.warning(
                "%s=%s: приложение рассчитано на один процесс. Троттлинг входа и токена установки и кэши хранятся в памяти процесса, "
                "поэтому лимиты подбора умножаются на число воркеров, а кэш одного воркера не видит записей другого. Запустите один "
                "воркер (см. docs/known-limitations.md).",
                name,
                raw,
            )
            return


def warn_if_remote_access_without_auth(auth_enabled: bool, client_networks: Sequence[IPNetwork]) -> None:
    """Доступ по сети открыт (в списке клиентов есть адреса не с этого компьютера), а аутентификация
    выключена — значит любой разрешённый адрес читает и меняет весь реестр без входа. Запуск не блокируется:
    администратор сам выбрал список адресов, а включить аутентификацию можно только на самом компьютере
    (services/auth/guards.require_setup_access) — поэтому подсказываем, как это сделать."""
    if auth_enabled or not has_remote_clients(client_networks):
        return
    logger.warning(
        "Доступ по сети открыт, но аутентификация выключена: любой компьютер из списка разрешённых клиентов может "
        "читать и менять реестр без входа. Включите её на этом компьютере: «Настройки → Аутентификация» (создайте "
        "администратора и включите вход)."
    )


def warn_if_host_check_disabled(auth_enabled: bool) -> None:
    """Проверка заголовка Host выключена ('*' в INFRA_REGISTRY_ALLOWED_HOSTS), а аутентификация выключена.

    Охранник same-origin сравнивает Origin с Host: при DNS-rebinding браузер жертвы шлёт Host: evil.example и Origin: http://evil.example,
    оба заголовка совпадают и запрос проходит — страница в браузере пользователя читает и меняет весь реестр. Предупреждение зависит
    только от самой опасной настройки, а не от типа БД (в отличие от warn_if_insecure_server_config, которая выходит на SQLite).
    Запуск НЕ блокируется: администратор мог выбрать '*' осознанно, например за прокси, который сам проверяет Host."""
    if auth_enabled or "*" not in config.settings.allowed_hosts:
        return
    logger.warning(
        "Проверка заголовка Host отключена (INFRA_REGISTRY_ALLOWED_HOSTS=*) при выключенной аутентификации: "
        "веб-страница в браузере пользователя может обратиться к реестру через DNS-rebinding. Перечислите реальные "
        "имена сервера в INFRA_REGISTRY_ALLOWED_HOSTS или включите аутентификацию."
    )


def warn_if_insecure_server_config(auth_enabled: bool) -> None:
    """Приложение официально поддерживает серверное развёртывание (Docker + PostgreSQL, см.
    docker-compose.yml) для нескольких сотрудников, а аутентификация по умолчанию выключена —
    рассчитано на однопользовательский локальный/EXE-сценарий (см. .env.example). В серверном сценарии
    выключенная аутентификация означает, что любой, кто достаёт до порта, имеет полный доступ на
    чтение/запись реестра (первичная настройка при этом защищена, см. services/auth/guards.require_setup_access),
    а явно заданный CORS '*' разрешает это ещё и чужим веб-страницам. Запуск НЕ блокируется — только
    предупреждение в лог; сам DATABASE_URL в сообщение не попадает, чтобы не светить пароль БД в логах."""
    if not config.settings.database_url.lower().startswith("postgresql"):
        return
    problems = []
    if not auth_enabled:
        problems.append("аутентификация выключена (AuthSettings.enabled=False)")
    if tuple(config.settings.cors_allowed_origins) == ("*",):  # поле Settings — кортеж
        problems.append("CORS разрешён для любого origin (INFRA_REGISTRY_CORS_ORIGINS=*)")
    if problems:
        logger.warning(
            "Небезопасная конфигурация серверного развёртывания на PostgreSQL: %s. Эти дефолты рассчитаны на "
            "локальный однопользовательский "
            "сценарий — для сервера, доступного нескольким сотрудникам, включите аутентификацию "
            "(см. docs/features.md, раздел «Аутентификация и авторизация») и "
            "ограничьте INFRA_REGISTRY_CORS_ORIGINS конкретными адресами.",
            "; ".join(problems),
        )
