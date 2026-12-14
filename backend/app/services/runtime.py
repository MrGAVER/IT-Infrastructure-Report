"""Реестр процессного состояния приложения: всё, что живёт в памяти процесса и не хранится в БД.

В памяти процесса лежат пять вещей: троттлинг входа (по паре «адрес + логин» и по адресу целиком), счётчик неверных токенов установки,
кэш планов согласования портов, кэш готовых экспортов диаграмм и кэш флага «аутентификация включена». Раньше они были разбросаны по
модулям, а их сброс (в тестах — четыре отдельные фикстуры) знал каждый потребитель по отдельности.

``AppRuntime`` даёт одно место, где это состояние перечислено и сбрасывается: ``app.state.runtime`` у приложения, созданного
``create_app()``. Реестр **живой**: свойства читают модульные имена в момент обращения, поэтому подмена экземпляра в тесте
(``monkeypatch.setattr(login, "login_throttle", …)`` — зафиксированный контракт пакета services/auth) видна и здесь.

Состояние остаётся процессным намеренно: приложение рассчитано на один процесс (SQLite, EXE) или на несколько с общей PostgreSQL, где
эти счётчики приблизительны (см. docs/known-limitations.md, «Известные ограничения»). Переход на общее хранилище (Redis и т. п.) —
замена реализации за этими пятью свойствами, а не правка потребителей.

Пример: ``app.state.runtime.reset()`` — очистить всё состояние (тесты, смена настроек без перезапуска).
"""

from __future__ import annotations

from .auth import guards as _guards
from .auth import login as _login
from .auth import settings as _auth_settings
from .export_cache import ExportCache
from .export_cache import export_cache as _export_cache
from .login_throttle import LoginThrottle
from .port_sync_plan_cache import PlanCache
from .port_sync_plan_cache import plan_cache as _plan_cache


class AppRuntime:
    """Живой реестр процессного состояния (см. модуль)."""

    @property
    def login_throttle(self) -> LoginThrottle:
        return _login.login_throttle

    @property
    def ip_throttle(self) -> LoginThrottle:
        return _login.ip_throttle

    @property
    def setup_token_throttle(self) -> LoginThrottle:
        return _guards.setup_token_throttle

    @property
    def plan_cache(self) -> PlanCache:
        return _plan_cache

    @property
    def export_cache(self) -> ExportCache:
        return _export_cache

    def throttles(self) -> tuple[LoginThrottle, LoginThrottle, LoginThrottle]:
        return (self.login_throttle, self.ip_throttle, self.setup_token_throttle)

    def reset(self) -> None:
        """Очищает всё процессное состояние. Чистятся экземпляры, назначенные на момент вызова."""
        for throttle in self.throttles():
            throttle.clear()
        self.plan_cache.clear()
        self.export_cache.clear()
        _auth_settings.reset_auth_enabled_cache()
