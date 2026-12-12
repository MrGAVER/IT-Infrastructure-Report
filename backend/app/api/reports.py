"""Формирование и скачивание отчётов: инвентаризация, журнал аудита."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from .. import config
from ..db import get_db
from ..reporting import build_report
from ..services.audit_export import audit_report_dir, build_audit_log_report, is_audit_report_name
from ..services.auth import require_admin_if_auth_enabled
from ..services.report_cleanup import cleanup_before_new_report
from ..services.report_limits import report_slot
from ..services.structural_appendix_docx import StructuralAppendixError, build_structural_appendix
from .report_schemas import InventoryReportRequest, StructuralAppendixRequest

router = APIRouter(tags=["Reports"])


@router.post("/api/v1/reports/inventory")
def generate_report(
    information_system_id: str | None = None, body: InventoryReportRequest | None = None, session: Session = Depends(get_db)
):
    """Excel-отчёт «Регламентный отчёт». Тело (необязательное): structural_unit_ids — ограничение оборудованием выбранных
    структурных единиц."""
    structural_unit_ids = (body or InventoryReportRequest()).structural_unit_ids
    with report_slot():
        cleanup_before_new_report(config.settings.report_dir)
        path = build_report(session, config.settings.report_dir, information_system_id, structural_unit_ids)
    return {"file_name": path.name, "download_url": f"/api/v1/reports/download/{path.name}"}


@router.post("/api/v1/reports/audit-log", dependencies=[Depends(require_admin_if_auth_enabled)])
def generate_audit_log_report(
    date_from: str | None = None, date_to: str | None = None, entity_type: str | None = None, session: Session = Depends(get_db)
):
    with report_slot():
        cleanup_before_new_report(config.settings.report_dir, audit=True)  # место освобождается в audit/: квоты корня и audit/ раздельные
        path = build_audit_log_report(session, config.settings.report_dir, date_from, date_to, entity_type)
    # Отчёт лежит в подкаталоге audit/ и скачивается отдельным эндпоинтом (только администратору); общий до него не дотягивается.
    return {"file_name": path.name, "download_url": f"/api/v1/reports/audit-log/download/{path.name}"}


@router.post("/api/v1/reports/structural-appendix")
def generate_structural_appendix(body: StructuralAppendixRequest | None = None, session: Session = Depends(get_db)):
    """Word-документ «Приложение к структурной схеме» (3 таблицы: линии связи, VLAN, оборудование).

    Тело (необязательное): is_name — короткое имя ИС для заголовков (по умолчанию «ЕАИС ТО»; ведущее «ЕАИС»/«ИС» в заголовках не
    дублируется), structural_unit_ids — ограничение оборудованием выбранных структурных единиц, как у регламентированного
    отчёта, include_reverse_links — добавить в таблицу 1 обратные подключения (как в Excel-отчёте)."""
    body = body or StructuralAppendixRequest()
    with report_slot():
        cleanup_before_new_report(config.settings.report_dir)
        try:
            path = build_structural_appendix(
                session,
                config.settings.report_dir,
                is_name=body.is_name,
                structural_unit_ids=body.structural_unit_ids,
                include_reverse_links=body.include_reverse_links,
            )
        except StructuralAppendixError as e:
            raise HTTPException(422, str(e)) from e
    return {"file_name": path.name, "download_url": f"/api/v1/reports/download/{path.name}"}


REPORT_MEDIA_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _report_not_found() -> HTTPException:
    return HTTPException(404, "Файл отчета не найден")


def _report_file_response(directory: Path, filename: str) -> FileResponse:
    """Файл отчёта строго из `directory` (не из его подкаталогов и не выше): после resolve() родитель должен совпасть с каталогом.

    Имя приходит из URL, поэтому может быть чем угодно, в том числе с нулевым байтом (`a%00b.xlsx`): файловая система такое имя не
    принимает, и Path.resolve() отвечает ValueError — без разбора это был бы 500, а не «файла нет». Любой отказ ОС при разборе
    имени (ValueError, OSError) — тоже «файл не найден»."""
    if not filename or "\x00" in filename or Path(filename).name != filename:
        raise _report_not_found()
    try:
        path = (directory / filename).resolve()
        in_directory = path.parent == directory.resolve() and path.is_file()
    except (OSError, ValueError):
        raise _report_not_found() from None
    if not in_directory:
        raise _report_not_found()
    return FileResponse(path, media_type=REPORT_MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"), filename=path.name)


@router.get("/api/v1/reports/audit-log/download/{filename}", dependencies=[Depends(require_admin_if_auth_enabled)])
def download_audit_log_report(filename: str):
    """Скачивание отчёта журнала аудита (логины, IP-адреса, неудачные входы) — только администратору. Роль проверяет зависимость самого
    маршрута, а файл ищется только в audit/: общий эндпоинт ниже туда не заглядывает, поэтому защита не зависит от имени файла."""
    return _report_file_response(audit_report_dir(config.settings.report_dir), filename)


@router.get("/api/v1/reports/download/{filename}")
def download_report(filename: str, request: Request):
    # Отчёты аудита лежат в подкаталоге и отсюда недоступны (ищется файл только в корне). Проверка по имени — второй слой, для файлов,
    # оставшихся в корне от прежних версий: отчёт журнала аудита (логины, IP-адреса, неудачные входы) — только администратору, иначе
    # имя файла из журнала прокси, истории браузера или чата открыло бы данные роли viewer. Идёт ДО поиска файла и по имени без учёта
    # регистра и формы Unicode (в Windows и macOS файл находится при любом регистре), а после resolve() — ещё раз по реальному имени файла.
    if is_audit_report_name(filename):
        require_admin_if_auth_enabled(request)
    response = _report_file_response(config.settings.report_dir, filename)
    if is_audit_report_name(Path(response.path).name):
        require_admin_if_auth_enabled(request)
    return response
