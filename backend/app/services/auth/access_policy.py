"""Какие операции чтения при включённой аутентификации закрыты для роли viewer — единое объявление.

Шлюз (auth/gate.py) режет viewer только на POST/PUT/PATCH/DELETE; чтение разрешено всем вошедшим, а закрытые разделы защищаются
зависимостями `require_admin*` на роутерах и маршрутах. Модель «разрешено, если не запретили» делает забытую зависимость на новом GET
незаметной, поэтому намерение записано здесь, а тест tests/test_viewer_read_matrix.py обходит схему OpenAPI и сверяет с ним фактические
ответы: объявили закрытый GET и забыли зависимость — тест упадёт; повесили зависимость и не объявили — упадёт тоже.

Новый GET только для администратора: повесьте зависимость (auth/guards.py) и добавьте его путь в ADMIN_ONLY_GET_PATHS (для маршрутов
generic-роутера — имя ресурса в ADMIN_ONLY_RESOURCES). Условный случай — скачивание отчёта по имени файла (api/reports.py,
`download_report`): отчёт журнала аудита закрыт проверкой имени, и в список путей он не входит."""

from __future__ import annotations

# Ресурсы generic-роутера /api/v1/resources/{resource}, которые читает только администратор. Журнал аудита (имена пользователей,
# IP-адреса, неудачные входы) есть и в MODEL_MAP, а зависимость require_admin_if_auth_enabled висит лишь на выделенном роутере
# /api/v1/audit-log, — без проверки по имени ресурса viewer читал бы журнал здесь. Запись в такие ресурсы закрыта отдельно: роль viewer
# не пишет вовсе, а audit-log ещё и в registry.READONLY_RESOURCES.
ADMIN_ONLY_RESOURCES = frozenset({"audit-log"})

# Шаблоны путей OpenAPI (как в app.openapi()["paths"]) GET-операций без параметра {resource}, закрытых для viewer.
ADMIN_ONLY_GET_PATHS = frozenset(
    {
        "/api/v1/audit-log",
        "/api/v1/audit-log/settings",
        "/api/v1/audit-log/{entry_id}/snapshot",
        "/api/v1/auth/users",
        "/api/v1/backup/settings",
        "/api/v1/reports/audit-log/download/{filename}",
    }
)

_RESOURCE_PATH_PREFIX = "/api/v1/resources/{resource}"


def is_admin_only_read(path: str, resource: str | None = None) -> bool:
    """Закрыт ли GET по шаблону пути OpenAPI для viewer. Для путей generic-роутера `resource` — подставленное имя ресурса."""
    if path == _RESOURCE_PATH_PREFIX or path.startswith(_RESOURCE_PATH_PREFIX + "/"):
        return resource in ADMIN_ONLY_RESOURCES
    return path in ADMIN_ONLY_GET_PATHS
