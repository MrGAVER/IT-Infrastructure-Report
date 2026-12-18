# РИС — Реестр ИТ-инфраструктуры

[![CI](https://github.com/MrGAVER/IT-Infrastructure-Report/actions/workflows/ci.yml/badge.svg)](https://github.com/MrGAVER/IT-Infrastructure-Report/actions/workflows/ci.yml)

Приложение для учёта информационных систем, физических устройств, сетевой инфраструктуры,
виртуальных машин, контейнеров и программных активов организации с выгрузкой регламентированного
Excel-отчёта из 4 листов (перечень ИС, инвентаризация физических устройств, организация
подключений, организация управления ВМ).

Стек: **FastAPI + SQLAlchemy + Alembic** на бэкенде, **Vue 3 + TypeScript + Vite** — фронтенд
(см. [Фронтенд](docs/frontend.md#фронтенд)), **SQLite** (локально/EXE) или **PostgreSQL** (Docker/сервер)
в качестве СУБД, выгрузка отчётов через **openpyxl**.

## Документация

Подробное описание вынесено в [docs/](./docs/README.md):

- **Установка и запуск:** [Docker](./docs/docker.md), [Локальный запуск без Docker](./docs/local-run.md), [Запуск как EXE (Windows)](./docs/windows-exe.md), [Периодические резервные копии](./docs/backups.md), [Безопасность по умолчанию](./docs/security.md), [Миграции Alembic](./docs/migrations.md)
- **Возможности и отчёты:** [Возможности](./docs/features.md), [Отчёт Excel](./docs/excel-report.md), [Приложение к структурной схеме (Word)](./docs/word-appendix.md), [Конструктор произвольных отчётов](./docs/report-builder.md)
- **Устройство проекта:** [Архитектура](./docs/architecture.md), [Фронтенд](./docs/frontend.md), [Структура проекта](./docs/project-structure.md), [Тестирование](./docs/testing.md)
- **Справка:** [Известные ограничения и заметки](./docs/known-limitations.md)

## Быстрый старт

Docker (PostgreSQL) — самый короткий путь; остальные варианты запуска — в [документации](./docs/README.md).

Перед первым запуском скопируйте `.env.example` в `.env` и задайте свой `POSTGRES_PASSWORD` и
`INFRA_REGISTRY_SETUP_TOKEN` (без них `docker compose` откажется стартовать; токен — длинная случайная строка,
например `openssl rand -hex 24`):

```bash
cp .env.example .env
# отредактируйте .env
docker compose up --build
```

После запуска приложение открывается на `http://localhost:8000`. Первичную настройку входа (создание администратора) подробно описывает раздел [«Безопасность по умолчанию»](./docs/security.md#безопасность-по-умолчанию);
тома, резервные копии и параметры окружения — в [Docker](./docs/docker.md) и [резервных копиях](./docs/backups.md). Без Docker: [локальный запуск](./docs/local-run.md), Windows: [EXE](./docs/windows-exe.md).

## История изменений

Полная хронология версий вынесена в отдельные файлы: текущие версии и блоки «Не выпущено» — [CHANGELOG.md](./CHANGELOG.md), более ранние — архивы по линиям версий в [docs/changelog/](./docs/changelog/) (записи в каждом файле идут от новых к старым).
Текущая версия: **2.166.1** (источник — `APP_VERSION` в `backend/app/config.py`; публичный `GET /api/v1/health` версию не отдаёт, она видна в `/openapi.json`, если включён `INFRA_REGISTRY_ENABLE_DOCS`).

