# Тестирование

[← Оглавление документации](./README.md) · [README](../README.md)

Два слоя тестов:

- **Лёгкие тесты бизнес-логики** (`test_computed.py`, `test_constants.py`, `test_referential_integrity.py`,
  `test_report_builder.py`, `test_report_grid.py`, `test_report_layout.py`, `test_report_registry_rows.py`, `test_report_seed_templates.py`, `test_report_seed_word_template.py`, `test_reporting.py`) — `unittest`, часть на облегчённом моке SQLAlchemy
  (`mock_sqlalchemy.py`) без тяжёлых зависимостей, не требуют `pip install`:
  ```bash
  cd backend
  python3 -m unittest discover -s tests -v
  ```
- **Интеграционные тесты HTTP-слоя** (`test_api.py`) — `fastapi.testclient.TestClient` поверх
  реальной SQLAlchemy-сессии на in-memory SQLite (см. `conftest.py`): реальные запросы, FK-констрейнты,
  конфликты 409, полный путь через API, а не только форматирование. Требуют dev-зависимостей:
  ```bash
  pip install -r backend/requirements-dev.txt   # либо точные версии CI: pip install --require-hashes -r backend/requirements-dev.lock
  pytest   # или: pytest backend/tests -v
  ```
  `pytest` из корня репозитория запускает оба слоя сразу (см. `pytest.ini`); `unittest discover`
  видит только первый (тесты `test_api.py` написаны в стиле pytest-фикстур, а не `unittest.TestCase`).
- **Скорость прогона backend** (~5 500 тестов): `pytest -n auto -m "not slow"` раскладывает их по ядрам (`pytest-xdist` из dev-зависимостей;
  на SQLite тесты независимы), а пять тестов на время (метка `slow`: `test_report_layout_performance.py` и `test_vsdx_export_performance.py`) идут отдельно: `pytest -m slow` —
  рядом с другим процессом они выходят за лимит; так же сделан шаг в CI. Без `-n` — для отладки (`--pdb`, `-s`). На PostgreSQL
  (`INFRA_REGISTRY_TEST_DATABASE_URL`) `-n auto` тоже работает: у каждого процесса xdist своя база `<база>_gw0`, `<база>_gw1`, …
  на том же сервере (создаётся и удаляется самим набором, роли нужно право `CREATEDB`). Внутри `conftest.py` ускорения:
  схема SQLite из моделей копируется из шаблона, а не строится в каждом тесте; результат `alembic upgrade` на пустой файловой SQLite
  запоминается на процесс (отключить: `INFRA_REGISTRY_TEST_NO_UPGRADE_CACHE=1`); PBKDF2 в тестах идёт на 1 000 итераций
  (тест, которому нужно боевое число, помечается `@pytest.mark.real_password_hashing`); стартовое наполнение справочников
  приложения (`seed_catalogs_on_startup`) и родительские записи для обхода OpenAPI (`openapi_walk.seed_path_values`) берутся
  из снимка in-memory SQLite, построенного настоящим кодом один раз на процесс, и только для нетронутой базы (отключить снимок
  стартового наполнения: `INFRA_REGISTRY_TEST_NO_STARTUP_IMAGE=1`); на PostgreSQL после теста `TRUNCATE`-ом очищаются только непустые таблицы
  (построчный `DELETE` не годится: после него запросы без `ORDER BY` возвращают строки не в порядке вставки). Тесты этих приёмов — `test_db_acceleration.py`.
  Для одноразового тестового сервера PostgreSQL заметно помогает отключённый fsync (`ALTER SYSTEM SET fsync = off` и ещё
  `synchronous_commit`, `full_page_writes`, затем `SELECT pg_reload_conf()`) — так сделано в job-ах CI; на рабочей базе этого делать нельзя.
- **Покрытие backend**: `pytest --cov` (настройки — `[tool.coverage]` в `pyproject.toml`, считаются и ветви; нужен
  `pytest-cov` из dev-зависимостей). Построчный отчёт: `coverage report` (или `coverage html`). Покрытие `backend/app` на SQLite — около 97 %, порог в `pyproject.toml` (`fail_under`) — 92 %; CI запускает тесты с `--cov`, печатает сводку в Summary job-а и
  падает, если покрытие ниже порога. Самые слабые места: `services/db_backup.py` (81 %: командная строка для Docker, на SQLite-тестах не
  выполняется целиком), `api/report_builder.py` (81 %), `services/crud/information_system.py` (86 %), `db.py` (88 %).
- **Тесты frontend-vue** (`frontend-vue/src/**/__tests__/*.spec.ts`, 301 файл, 4 461 тест) — Vitest +
  `@vue/test-utils` на `jsdom` (см. `vitest.config.ts`): сторы Pinia (catalogs, devices, auth,
  connections, vlans и т. д.), утилиты (`utils/gridCoverage.ts`, `utils/reportEntityPaths.ts` и
  др.) и компоненты, включая модалки, рендерящиеся через `Teleport`. Не e2e — без реального
  браузера и клика по живым формам, но покрывают бизнес-логику компонентов и сторов напрямую.
  ```bash
  cd frontend-vue
  npm install
  npm test   # vitest run
  ```
  Подробности состава и статус по экранам — в [`frontend-vue/README.md`](../frontend-vue/README.md).
- **E2E в настоящем браузере** (`frontend-vue/e2e/`, Playwright + Chromium; запуск — `npm run e2e`, в CI — отдельный job `e2e`):
  то, чего не видит jsdom, — раскладка на телефоне, контраст текста (axe-core), фокус и Tab в окнах, живые области уведомлений,
  подсказка прокрутки таблиц, ортогональные рёбра диаграммы, конфликт при одновременной правке записи в двух вкладках. Состав и переменные окружения — в
  [`frontend-vue/README.md`](../frontend-vue/README.md#e2e-проверки-интерфейса-playwright).

- **Задания CI** (`.github/workflows/ci.yml`): `test` (линтеры, аудит зависимостей, backend с покрытием, frontend: типы, сборка, vitest; сборка и smoke-запуск
  Docker-образа), `e2e` (Playwright), `compose-postgres` (приложение и PostgreSQL через `docker compose`), `test-postgres` и `test-postgres-migrations`
  (backend на PostgreSQL 16: схема из моделей и из миграций), `changes` (решает, нужны ли Windows-задания: на PR — только если правились `launcher.py`,
  `infra_registry.spec`, `pyproject.toml`, `pytest.ini`, `installer/`, `backend/`, `frontend-vue/` или сам `ci.yml`; push, расписание и ручной запуск проверяют
  Windows всегда), `windows-smoke` (windows-latest: платформозависимые тесты — резервные копии, замок базы, спецификация PyInstaller, сборка `.bat` — и запуск
  `launcher.py` с проверкой `/api/v1/health`) и `build-windows` (сборка EXE, проверка уязвимостей, smoke-запуск готового EXE; ещё и раз в неделю по расписанию).
  Остальные задания по расписанию пропускаются.

Дополнительно при каждом изменении проверяются:

- `mypy` (критичные пакеты `services/auth`, `config`, `services/crud`: обязательные аннотации функций; модули `crud` с неразобранными замечаниями
  перечислены в `[tool.mypy]` в `pyproject.toml` с `ignore_errors`, список только сокращается);
- `ruff check .` и `ruff format --check backend` (форматтер применяется ко всему backend, кроме исторических миграций; список файлов-исключений пуст,
  и тест не даёт добавить в него файл; предел `line-length` = 140: его проверяет тест, строки backend длиннее предела не проходят), а также `bandit -r backend/app -ll`. Расширенный набор правил ruff (bugbear `B`, `SIM`, `PERF`, `RUF100`, `BLE001`) действует для кода приложения;
  для тестов и исторических миграций `B`, `SIM` и `PERF` отключены, а `zip()` в коде приложения всегда с `strict=`. Коммиты, которые только форматировали
  код, перечислены в `.git-blame-ignore-revs` (локально: `git config blame.ignoreRevsFile .git-blame-ignore-revs`);
- бюджет «неожиданных» пропусков: CI запускает `pytest -rs` и падает, если пропущено больше тестов, чем объяснено
  (`INFRA_REGISTRY_MAX_UNEXPECTED_SKIPS`, плагин `backend/tests/skip_budget.py`; отбор по SQLite/PostgreSQL не считается);
- `python -m py_compile` по всему backend;
- `vue-tsc -b` — проверка типов TypeScript по всему `frontend-vue/` (часть `npm run build`, см.
  `frontend-vue/package.json`), без реального запуска в браузере;
- целостность цепочки Alembic-миграций (единственная линейная цепочка без разветвлений);
- сквозная симуляция построения отчёта (`build_report()`) на подготовленных тестовых данных.
