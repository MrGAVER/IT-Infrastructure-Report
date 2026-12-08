"""Смоук работающего приложения в docker compose: создание отчётов и экспорт диаграммы при `read_only: true`.

Не pytest: запускается из CI (job compose-postgres) на хосте, по HTTP, и вручную. Только стандартная библиотека.
Проверяет то, что падает первым при read-only корне контейнера: запись отчётов в /app/data/reports, временные каталоги в /tmp
(экспорт Visio собирается во временном каталоге) и запись в БД.

Использование (стек уже поднят: `docker compose up -d --build`):
    python backend/tests/tools/compose_read_only_smoke.py
Адрес меняет SMOKE_BASE (по умолчанию http://127.0.0.1:8000/api/v1). Выход 0 — всё прошло; иначе в stderr первая причина.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8000/api/v1")
ORIGIN = BASE.split("/api/", 1)[0]


def call(method: str, path: str, body=None, expect=(200, 201)):
    """JSON-ответ как объект, любой другой — как байты; статус вне `expect` — AssertionError с началом тела ответа."""
    data = None if body is None else json.dumps(body).encode()
    url = path if path.startswith("http") else BASE + path
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            status, payload = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, payload = error.code, error.read()
    if status not in expect:
        raise AssertionError(f"{method} {path} → {status}: {payload[:400]!r}")
    return json.loads(payload) if payload[:1] in (b"{", b"[") else payload


def create_network() -> None:
    """Два коммутатора с портами и связью: без данных диаграмма и отчёты были бы пустыми и не упражняли бы запись."""
    category = call("GET", "/resources/device-categories?limit=1")["items"][0]["id"]
    device_type = call("POST", "/resources/device-types", {"name": "Коммутатор (read_only)", "category_id": category})["id"]
    vlan = call("POST", "/resources/vlans", {"vlan_id": 10, "name": "VLAN 10"})["id"]
    call("POST", "/resources/device-type-vlans", {"device_type_id": device_type, "vlan_id": vlan})
    devices = [
        call("POST", "/resources/devices", {"device_type_id": device_type, "serial_number": f"RO-{i}", "system_name": f"SW-RO-{i}"})["id"]
        for i in (1, 2)
    ]
    for index, device in enumerate(devices, 1):
        port = {
            "name": f"Gi0/{index}",
            "vlan_mode": "trunk",
            "vlan_ids": [vlan],
            "ips": [{"ip_address": f"10.1.{index}.1", "prefix_length": 24}],
        }
        call("PUT", f"/devices/{device}/interfaces", {"interfaces": [port]}, expect=(200,))
    ports = {item["physical_device_id"]: item["id"] for item in call("GET", "/resources/interfaces?limit=100")["items"]}
    link_type = call("POST", "/resources/connection-types", {"name": "Витая пара (read_only)"})["id"]
    call(
        "POST",
        "/resources/connections",
        {"source_interface_id": ports[devices[0]], "destination_interface_id": ports[devices[1]], "connection_type_id": link_type},
    )


def check_reports() -> None:
    """Excel-отчёт и документ Word создаются в каталоге данных и скачиваются; оба — zip-контейнеры (сигнатура PK)."""
    for kind in ("inventory", "structural-appendix"):
        report = call("POST", f"/reports/{kind}", {})
        assert report.get("file_name"), f"отчёт {kind} не создан: {report}"
        content = call("GET", ORIGIN + urllib.parse.quote(report["download_url"]), expect=(200,))  # в имени файла есть кириллица
        assert content[:2] == b"PK", f"отчёт {kind}: файл не похож на zip-контейнер Office"


def check_diagram_export() -> None:
    """Диаграмма и все форматы экспорта; vsdx собирается во временном каталоге и копируется из шаблона — это запись в /tmp."""
    diagram = call("POST", "/diagrams", {"name": "Смоук read_only"})["id"]
    for export_format, signature in (("svg", b"<svg"), ("drawio", b"<mxfile"), ("vsdx", b"PK")):
        content = call("GET", f"/diagrams/{diagram}/export?format={export_format}", expect=(200,))
        assert content, f"экспорт {export_format}: пустой ответ"
        assert signature in content[:2000], f"экспорт {export_format}: нет сигнатуры {signature!r}, начало: {content[:80]!r}"


def main() -> int:
    try:
        assert call("GET", "/health")["status"] == "ok"
        create_network()
        check_reports()
        check_diagram_export()
    except Exception as error:  # noqa: BLE001 — смоук: любая ошибка = провал
        print(f"ПРОВАЛ: {error}", file=sys.stderr)
        return 1
    print("OK: отчёты (xlsx, docx) и экспорт диаграммы (svg, drawio, vsdx) работают")
    return 0


if __name__ == "__main__":
    sys.exit(main())
