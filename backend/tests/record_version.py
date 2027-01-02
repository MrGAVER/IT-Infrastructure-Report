"""PUT /resources/{ресурс}/{id} так, как это делает форма: сервер требует версию записи (expected_updated_at), прочитанную
перед правкой.

Пример: put_record(client, f"/api/v1/resources/racks/{rack_id}", {"height_u": 45})
"""

from __future__ import annotations

from typing import Any


def put_record(client: Any, url: str, changes: dict[str, Any], **kwargs: Any) -> Any:
    """Читает запись и отправляет изменения вместе с её версией. Записи нет — уходит без версии, и сервер отвечает 404."""
    version = client.get(url, **kwargs).json().get("updated_at")
    return client.put(url, json={**changes, "expected_updated_at": version}, **kwargs)
