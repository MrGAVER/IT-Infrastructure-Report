"""Код-ревью 2.164.0, п. 4: невозможное имя файла в адресе скачивания отчёта — это 404, а не 500.

`GET /api/v1/reports/download/a%00b.xlsx` и `GET /api/v1/reports/audit-log/download/a%00b.xlsx` падали с `ValueError: embedded null byte`
внутри Path.resolve(): необработанное исключение, доступное без входа при настройках по умолчанию. Утечки данных не было.

Запуск: pytest backend/tests/test_report_download_bad_names.py -v
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app import config
from app.services.audit_export import audit_report_dir

DOWNLOAD = "/api/v1/reports/download/{}"
AUDIT_DOWNLOAD = "/api/v1/reports/audit-log/download/{}"
BAD_NAMES = [
    "a%00b.xlsx",
    "%00",
    "report.xlsx%00",
    "..",
    "%2e%2e",
    "..%2fsecret.xlsx",
    "%5c..%5csecret.xlsx",
    "a" * 300 + ".xlsx",
    "net-takogo.xlsx",
]


@pytest.mark.parametrize("template", [DOWNLOAD, AUDIT_DOWNLOAD])
@pytest.mark.parametrize("name", BAD_NAMES)
def test_an_impossible_or_missing_report_name_is_404_not_500(client, template, name):
    # Часть имён («..», «%2f») не доходит до обработчика: клиент сворачивает точечные сегменты, а «/» не подходит под маршрут —
    # там 404 даёт сам маршрутизатор. Остальные проходят весь путь до _report_file_response.
    assert client.get(template.format(name)).status_code == 404


@pytest.mark.parametrize("template", [DOWNLOAD, AUDIT_DOWNLOAD])
@pytest.mark.parametrize("name", ["a%00b.xlsx", "%00", "report.xlsx%00", "a" * 300 + ".xlsx", "net-takogo.xlsx"])
def test_the_handler_answers_with_its_own_message(client, template, name):
    response = client.get(template.format(name))
    assert response.status_code == 404
    assert response.json()["detail"] == "Файл отчета не найден"


@pytest.mark.parametrize(
    ("template", "directory"),
    [(DOWNLOAD, lambda: Path(config.settings.report_dir)), (AUDIT_DOWNLOAD, lambda: audit_report_dir(config.settings.report_dir))],
)
def test_a_real_report_file_is_still_served(client, template, directory):
    target = Path(directory())
    target.mkdir(parents=True, exist_ok=True)
    (target / "real-report.xlsx").write_bytes(b"PK-test-content")

    response = client.get(template.format("real-report.xlsx"))

    assert response.status_code == 200
    assert response.content == b"PK-test-content"
