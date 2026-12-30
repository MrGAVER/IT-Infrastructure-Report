"""Раздача собранного Vue-интерфейса (frontend-vue/dist): хэшированные ресурсы и SPA-фоллбэк для клиентского роутинга.

``install_frontend(application, frontend_dir)`` вызывается в конце сборки приложения (main.create_app) — после всех роутеров: фоллбэк
ловит любой путь, не подошедший более специфичному маршруту, поэтому порядок регистрации важен (см. комментарий у ``spa_fallback``).
"""

from __future__ import annotations

import logging
import re
from html import escape
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from . import config
from .services.request_path import public_prefix

logger = logging.getLogger(__name__)

# SPA-фоллбэк для клиентского роутинга Vue (vue-router в режиме createWebHistory(), см.
# frontend-vue/src/router/index.ts) — прямой переход или обновление страницы на, например,
# '/vms' должны вернуть index.html (а не 404), чтобы роутер сам открыл нужный экран на
# клиенте, ровно как 'try_files $uri /index.html' в типичном nginx-конфиге для SPA.
#
# ВАЖНО: регистрируется САМЫМ ПОСЛЕДНИМ (в create_app() — после всех include_router и mount) —
# Starlette проверяет маршруты в порядке регистрации и возвращает первое совпадение, поэтому
# любой более специфичный путь (/api/..., /assets/..., /icons.svg, /favicon.ico — все объявлены
# раньше) перехватывается им первым, а этот catch-all ловит только то, что не подошло ни одному
# из них. /api/* исключён явно: иначе опечатка в пути API или обращение к несуществующему
# эндпоинту молча превращалось бы в 200 с HTML вместо честного 404, маскируя реальную ошибку
# интеграции.
_DOCS_PATHS = frozenset({"docs", "redoc", "openapi.json", "docs/oauth2-redirect"})


# Атрибуты src/href с путём от корня сайта («//хост» не трогаем) и пустой <meta>, из которого интерфейс узнаёт префикс.
_ROOT_URL = re.compile(r'(\s(?:src|href)=")/(?!/)')
_APP_BASE_META = re.compile(r'(<meta name="app-base" content=")(")')


def _index_under_prefix(html: str, prefix: str) -> str:
    """index.html для приложения под префиксом (--root-path): сборка общая, поэтому пути дописываются при отдаче."""
    safe = escape(prefix, quote=True)
    html = _ROOT_URL.sub(lambda match: f"{match[1]}{safe}/", html)
    return _APP_BASE_META.sub(lambda match: f"{match[1]}{safe}{match[2]}", html)


def spa_fallback(full_path: str, request: Request) -> Response:
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(404, "Not Found")
    if full_path in _DOCS_PATHS:
        # Документация выключена (иначе маршрут ответил бы раньше этого фоллбэка): честный 404, а не 200 с HTML оболочки.
        raise HTTPException(404, "Not Found")
    index = config.settings.frontend_dir / "index.html"
    if not index.is_file():
        # Фоллбэк стоит вне шлюза доступа (он закрывает только /api/*): абсолютный путь раскрыл бы любому посетителю структуру каталогов
        # сервера, поэтому в ответ он не попадает — только в журнал.
        logger.error("Файл интерфейса не найден: %s. Соберите frontend-vue (npm run build).", index)
        raise HTTPException(
            500, "Интерфейс не собран: отсутствует каталог сборки frontend-vue/dist. Выполните npm run build в каталоге frontend-vue."
        )
    prefix = public_prefix(request.scope)
    if prefix:
        return HTMLResponse(_index_under_prefix(index.read_text(encoding="utf-8"), prefix))
    return FileResponse(index, media_type="text/html; charset=utf-8")


def install_frontend(application: FastAPI, frontend_dir: Path) -> None:
    """Vue-фронтенд — единственный UI. Vite кладёт хэшированные JS/CSS-чанки в assets/ и ссылается на них абсолютными путями
    '/assets/...' (см. frontend-vue/vite.config.ts и собранный dist/index.html). SPA-фоллбэк регистрируется САМЫМ ПОСЛЕДНИМ: иначе он
    перехватывал бы более специфичные пути."""
    assets_dir = frontend_dir / "assets"
    if assets_dir.is_dir():
        application.mount("/assets", StaticFiles(directory=assets_dir), name="vue-assets")
    application.add_api_route("/{full_path:path}", spa_fallback, methods=["GET"], include_in_schema=False)
