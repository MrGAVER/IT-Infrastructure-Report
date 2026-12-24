"""Шлюз доступа решает по тому же пути, по которому маршрутизатор выбирает обработчик (scope["path"]).

`request.url.path` разбирает уже декодированный путь повторно: `%3F` и `%23` в нём обрезали хвост, и шлюз судил не о том адресе,
который обслуживает приложение.
"""

from __future__ import annotations

import pytest
from test_auth import _bootstrap_admin


@pytest.mark.parametrize("path", ["/api/v1/health%3F", "/api/v1/auth/status%23x"])
def test_a_path_that_only_looks_public_still_requires_authentication(client, path):
    _bootstrap_admin(client)
    client.cookies.clear()

    assert client.get(path).status_code == 401
