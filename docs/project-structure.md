# Структура проекта

[← Оглавление документации](./README.md) · [README](../README.md)

```text
backend/
  app/
    api/            — роутеры FastAPI: system (health, диагностика), resources (generic CRUD), devices,
                        vlan, device_stacks, vms, reports, listings, frontend_assets, report_builder, auth, ...
                        (обработчики только разбирают запрос и вызывают services/)
    services/        — crud/ (пакет: generic CRUD и синхронизация вложенных коллекций, см. ниже),
                        auth/ (пакет: пароли, сессии, блокировка учётной записи после неверных паролей, пользователи, вход,
                        шлюз доступа к /api/*, зависимости эндпоинтов, заголовки безопасности),
                        diagram_export/ (пакет: экспорт диаграммы в .svg, .drawio и .vsdx), vsdx_process (рендер .vsdx в
                        дочернем процессе с таймаутом), export_cache (кэш готовых экспортов), body_limit (предел размера
                        тела запроса), device_label (единое правило подписи устройства),
                        consistency/ (пакет: проверки согласованности и полноты данных, одобрение проблем, готовность отчёта),
                        instance_lock (защита от второй копии приложения на одной базе SQLite), db_backup (копия базы перед
                        миграцией и плановые копии), backup_scheduler и backup_settings (планировщик плановых копий SQLite и их
                        настройка из интерфейса), exe_settings (файл настроек рядом с EXE),
                        vlan_operations (VLAN: панель, домены, копирование, массовое назначение), device_stacks,
                        validation, serialization, catalogs, computed, constants,
                        report_meta/report_engine/report_grid/report_render (конструктор отчётов),
                        excel_layout (оформление листов регламентированного Excel-отчёта: рамки записей,
                        объединение повторяющихся ячеек, закрепление шапки, подбор ширины колонок и высоты
                        шапки по переносу строк — заголовки не обрезаются; общая модель переноса используется
                        и конструктором отчётов), excel_safety
    main.py          — application factory (`create_app`, `lifespan`, мидлвари) и подготовка данных при старте
    startup_checks.py — предупреждения о небезопасной конфигурации при старте (`run_startup_checks`)
    error_handlers.py — обработчики ошибок БД: 409 (ссылочная целостность), 422 (тип значения), 503 (база занята)
    spa.py           — раздача собранного интерфейса: `/assets` и SPA-фоллбэк
    config.py        — конфигурация (неизменяемый `Settings`, окружение читается один раз при импорте; каталоги создаёт `ensure_data_dirs()`), версия приложения
    alembic_filters.py — фильтр сравнения схемы для `alembic check` (его импортирует alembic/env.py)
    db.py             — подключение к БД
    reporting/        — генерация регламентированного Excel-отчёта (4 листа): `data.py` — типизированный `ReportData` и загрузка
                        из БД, `labels.py`/`headers.py` — подписи и заголовки, `sheet_is.py`, `sheet_devices.py`, `sheet_connections.py`,
                        `sheet_vms.py` — по модулю на лист, `build.py` — сборка книги
  alembic/            — миграции БД
  docker-entrypoint.sh — точка входа образа: копия SQLite → `alembic upgrade head` → сервер
  tests/              — тесты backend (pytest; часть файлов в стиле unittest)
frontend-vue/         — единственный UI приложения (Vue 3 + TypeScript + Vite + Pinia)
  src/
    views/            — экраны-маршруты: Dashboard, Devices, InformationSystems, VMs,
                        Connections, VLANs, Containers, Reports, ReportTemplates (+ два
                        визуальных редактора шаблонов), Settings, Login, AuditLog,
                        Buildings, StructuralUnits, OtherCatalogs
    components/        — модалки форм (на общей основе BaseModal) и переиспользуемые редакторы (DeviceFormModal,
                        DeviceInterfacesEditor, GridCellInspector, DocxTableBlockEditor и т. д.)
    stores/            — Pinia-сторы (catalogs, devices, auth, vlans, reportTemplates и т. д.)
    api/               — HTTP-клиент и типы (client.ts, types/ — типы по доменам, reportTemplates.ts и т. д.)
    router/, layout/, composables/, directives/, utils/, styles/
    __tests__/          — рядом с исходником каждого модуля, 301 файл / 4 461 тест (Vitest)
  e2e/                 — проверки в настоящем Chromium (Playwright), см. frontend-vue/README.md
  dist/                — production-сборка (`npm run build`), раздаётся бэкендом на `GET /`
installer/            — скрипты сборки Windows EXE
launcher.py            — точка входа для EXE (замок базы, копия и миграции, запуск сервера)
docker-compose.yml     — приложение, PostgreSQL и сервисы резервных копий (профили `backup`, `backup-schedule`)
```

## Зависимости backend

`backend/requirements.txt`, `requirements-dev.txt` и `requirements-build.txt` задают допустимые диапазоны версий; **точные
версии с хешами** зафиксированы в `backend/requirements.lock` (runtime), `backend/requirements-dev.lock` (runtime + тесты и
анализ) и `backend/requirements-build.lock` (runtime + PyInstaller для сборки EXE). Docker-образ, CI и сборка EXE
(`installer/build_windows.bat`) ставят пакеты из lock-файлов (`pip install --require-hashes -r ...`), поэтому сборка завтра даёт те
же версии, что сегодня, а подмена пакета на PyPI не пройдёт проверку хеша. Версии общих пакетов во всех трёх lock-файлах
одинаковы: в EXE попадает ровно то, что тестируется в CI. Lock универсальный (Linux, Windows, macOS), Python 3.12. Скрипт
сборки EXE не обновляет `pip` отдельно (версия из venv Python 3.12 понимает `--require-hashes`, а нужная версия закреплена
в самом `requirements-build.lock`) и не удаляет лишние пакеты из уже существующего `.venv`: для воспроизводимой сборки удалите
каталог `.venv` перед запуском.

Обновление после правки `requirements*.txt` (или чтобы подтянуть свежие версии в пределах диапазонов):

```bash
pip install uv
cd backend
uv pip compile requirements.txt       --universal --generate-hashes --python-version 3.12 -o requirements.lock       --no-header
uv pip compile requirements-dev.txt   --universal --generate-hashes --python-version 3.12 -o requirements-dev.lock   --no-header
uv pip compile requirements-build.txt --universal --generate-hashes --python-version 3.12 -o requirements-build.lock --no-header
# подтянуть новые версии: добавьте --upgrade (или --upgrade-package <имя> для одного пакета), затем прогоните тесты
```

CI проверяет, что lock-файлы актуальны (пересборка не даёт diff), запускает `pip-audit` по `requirements.lock` (блокирует сборку)
и по `requirements-build.lock` (только сообщает: PyInstaller и его хуки иногда дают замечания, не относящиеся к рантайму).
Те же проверки выполняет `installer/build_windows.bat` при сборке EXE, а job `build-windows` гоняет этот скрипт на windows-latest.
Кроме того, CI запускает `bandit -r backend/app -ll` — статический анализ безопасности собственного кода (срабатывания среднего и
высокого уровня блокируют слияние; неактуальные помечены в коде `# nosec Bxxx # пояснение`).

**Цепочка поставок.** Базовые образы `backend/Dockerfile` закреплены по digest (`python:3.12-slim@sha256:…`), поэтому образ,
собранный завтра, состоит из тех же слоёв, что проверенный сегодня. Тег оставлен для читателя и Dependabot: файл
`.github/dependabot.yml` включает еженедельные PR на обновление pip, npm, базовых образов (тег и digest вместе) и действий GitHub
Actions (они закреплены по SHA). PR с обновлением Python-зависимости покажет красный шаг «Lock-файлы backend актуальны», пока
lock не пересобран командами выше. Digest вручную: `docker buildx imagetools inspect python:3.12-slim` (строка `Digest`).

Dependabot **не предлагает** смену версии Python в образе и мажорное обновление TypeScript (в `dependabot.yml` для них задан `ignore`): CI,
lock-файлы и тесты идут на Python 3.12, а TypeScript 7 пока не ставится из-за peer-зависимостей `vue-tsc` и `typescript-eslint`. Исправления безопасности для
закреплённых линий приходят обновлением digest того же тега (`python:3.12-slim`, `node:26-slim`) и патч-обновлениями. Node (LTS 26, поддержка до 30.04.2029) не заблокирован:
образ и CI обязаны жить на одной версии (`test_the_pinned_images_match_the_versions_ci_runs_on` сверяет `FROM` в Dockerfile с `node-version` и `python-version` в `ci.yml`), поэтому PR Dependabot
на новую линию Node красный, пока `node-version` в `ci.yml` не поднят той же миграцией. Смена версии Python или Node — отдельная миграция (Dockerfile, `ci.yml`, lock-файлы и тесты вместе).

**`npm audit` при сборке EXE.** `npm ci` в `installer/build_windows.bat` печатает итог `npm audit` по всему дереву, включая dev-инструменты
(ESLint, Vitest), хотя блокирующий gate — и в CI, и следом за `npm ci` в том же скрипте — смотрит только runtime-зависимости (`npm run audit:gate` — `npm audit --omit=dev`, уровень high и выше,
с явным списком исключений в `frontend-vue/scripts/audit-gate.mjs`: id advisory, причина и срок; сейчас список пуст (исключение для `picomatch`,
GHSA-fc5q-39xc-vjpf, снято: advisory отозван); подробности — `frontend-vue/README.md`, «Аудит зависимостей»). Без блока `overrides` сборка
показывала бы 12 замечаний уровня moderate — два пакета в цепочках `typescript-eslint` и `@vue/test-utils` → `js-beautify`: `minimatch`
(GHSA-g3hv-75wg-m249, отказ в обслуживании при разборе шаблона) и `glob` (GHSA-3g3m-2fjr-6pw4, обход отмены через `AbortSignal`). В
собранный интерфейс (`dist/`) они не попадают. Закрыто блоком `overrides` в `frontend-vue/package.json` (`minimatch` `^11.0.8`, `glob`
`^14.0.6`): исправленные версии есть, но родительские пакеты ещё требуют прежние диапазоны. Блок нужно убрать, когда `typescript-eslint`
и `js-beautify` сами перейдут на исправленные версии (проверка: удалить блок, `npm install`, `npm audit`). `npm audit fix --force` не
используйте: он «исправляет» понижением `typescript-eslint` до 8.36.0, `eslint-plugin-vue` до 10.2.0 и `@vue/test-utils` до 2.4.11.

## Пакет `backend/app/services/crud/`

Бывший `crud.py` на 1382 строки разрезан по ответственностям; публичный API (`from app.services.crud import ...`)
прежний. Зависимости идут в одну сторону, циклов нет (проверяет `tests/test_crud_package.py`):

| Модуль | Ответственность |
| --- | --- |
| `columns.py`, `payload.py` | модель по ключу ресурса, разрешённые колонки; схемы Pydantic и проверка неизвестных ключей |
| `audit_log.py` | запись в журнал аудита (`audit`) |
| `validators.py` | реестр доменных валидаторов по моделям, слот в стойке |
| `generic.py`, `deletion.py` | список, создание, правка; удаление и проверка ссылающихся записей |
| `vlan_domains.py` | согласование VLAN устройств с VLAN-доменами |
| `owned_rows.py` | открытые порты, IP-адреса, ПО владельца (устройство, ВМ, интерфейс) |
| `interfaces.py`, `device_vlans.py` | порты устройства и их группы; VLAN устройства |
| `subinterfaces.py` | подинтерфейсы порта (таблица `device_subinterfaces`), их IP и открытые порты |
| `interface_group_subinterfaces.py` | подинтерфейсы групп портов: проверка, шаблоны (`interface_group_subinterfaces` + их IP и открытые порты), запись в порты группы |
| `information_system.py` | детали информационной системы (протоколы ИС проверяются как открытые порты ВМ) |
| `versioning.py` | версия родительской записи: правка вложенных списков (IP, открытые порты, ПО, VLAN, порты, подинтерфейсы) двигает `updated_at` родителя, только если данные действительно изменились — основа токена `expected_updated_at` |
| `hooks.py` | реестр хуков универсального CRUD (проверки и побочные действия по ресурсам) |

Если тест подменяет функцию (`monkeypatch`), патчить нужно модуль, который её вызывает (например,
`app.services.crud.deletion`), а не пакет `crud`.
