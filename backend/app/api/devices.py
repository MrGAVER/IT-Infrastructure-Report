from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from ..constants import MAX_PAGE_OFFSET, MAX_SEARCH_LENGTH
from ..db import get_db
from ..models import PhysicalDevice
from ..schemas import DeployedSoftwareSync, DeviceDependentsResolve, DeviceInterfacesSync, DeviceVlansSync
from ..services.crud import (
    get_device_interface_ips,
    get_device_interface_open_ports,
    get_device_interface_vlans,
    get_device_subinterfaces,
    get_interface_groups,
    sync_device_deployed_software,
    sync_device_vlans,
    sync_interfaces,
)
from ..services.device_dependents import resolve_dependents as resolve_host_dependents
from ..services.cascade_delete import preview, remove
from ..services.device_deletion import DEVICE
from ..services.device_connectivity import list_device_options, list_free_interfaces, list_interface_connections
from ..services.serialization import enrich_devices

router = APIRouter(prefix="/api/v1/devices", tags=["Devices"])


@router.put("/{device_id}/interfaces")
def sync_device_interfaces(device_id: str, payload: DeviceInterfacesSync, session: Session = Depends(get_db)):
    return sync_interfaces(device_id, payload.model_dump(exclude_unset=True), session)


@router.put("/{device_id}/vlans")
def sync_vlans(device_id: str, payload: DeviceVlansSync, session: Session = Depends(get_db)):
    return sync_device_vlans(device_id, payload.model_dump(exclude_unset=True), session)


@router.put("/{device_id}/deployed-software")
def sync_deployed_software(device_id: str, payload: DeployedSoftwareSync, session: Session = Depends(get_db)):
    return sync_device_deployed_software(device_id, payload.model_dump(exclude_unset=True), session)


@router.get("/{device_id}/interface-groups")
def interface_groups(device_id: str, session: Session = Depends(get_db)):
    return get_interface_groups(device_id, session)


@router.get("/{device_id}/interface-vlans")
def device_interface_vlans(device_id: str, session: Session = Depends(get_db)):
    """VLAN всех портов устройства (с учётом «Все VLAN») — для формы устройства; ответ ограничен одним устройством."""
    return get_device_interface_vlans(device_id, session)


@router.get("/{device_id}/interface-ips")
def device_interface_ips(device_id: str, session: Session = Depends(get_db)):
    """IP-адреса всех портов устройства — для формы устройства; ответ ограничен одним устройством."""
    return get_device_interface_ips(device_id, session)


@router.get("/{device_id}/interface-open-ports")
def device_interface_open_ports(device_id: str, session: Session = Depends(get_db)):
    """Открытые порты всех портов устройства — для формы устройства; ответ ограничен одним устройством."""
    return get_device_interface_open_ports(device_id, session)


@router.get("/{device_id}/subinterfaces")
def device_subinterfaces(device_id: str, session: Session = Depends(get_db)):
    """Подинтерфейсы всех портов устройства (с IP-адресами и открытыми портами) — для формы устройства."""
    return get_device_subinterfaces(device_id, session)


@router.get("/{device_id}/free-interfaces")
def free_interfaces(
    device_id: str,
    q: str | None = Query(None, max_length=MAX_SEARCH_LENGTH),
    include: list[str] = Query(default=[]),
    offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET),
    limit: int = Query(100, ge=1, le=500),
    session: Session = Depends(get_db),
):
    """Свободные порты устройства (без активного подключения) для выбора соседа в форме подключения.
    include — id портов, которые вернуть даже занятыми (текущий сосед, порты, освобождаемые формой)."""
    return list_free_interfaces(device_id, session, q=q, include=include, offset=offset, limit=limit)


@router.get("/{device_id}/interface-connections")
def interface_connections(device_id: str, session: Session = Depends(get_db)):
    """Действующие подключения портов устройства со сведениями о соседнем порте и устройстве."""
    return list_interface_connections(device_id, session)


@router.get("/options")
def device_options(
    q: str | None = Query(None, max_length=MAX_SEARCH_LENGTH),
    include: list[str] = Query(default=[]),
    exclude: list[str] = Query(default=[]),
    offset: int = Query(0, ge=0, le=MAX_PAGE_OFFSET),
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_db),
):
    """Устройства для выбора соседа в форме подключения (поиск и страницы, без полного списка устройств).
    include — id устройств, которые вернуть независимо от поиска (текущий сосед); exclude — id, которые не возвращать."""
    return list_device_options(session, q=q, include=include, exclude=exclude, offset=offset, limit=limit)


@router.get("/{device_id}")
def get_device(device_id: str, session: Session = Depends(get_db)):
    """Одно устройство в том же виде, что и элемент списка GET /devices: с вычисляемыми полями (management_ips,
    embedded_os_name, vlan_summary, stack_*). Общий GET /resources/devices/{id} отдаёт только колонки таблицы — по нему
    строка реестра после сохранения теряла «ОС» и «IP управления». Объявлен после /options: иначе «options» читался бы как id."""
    device = session.get(PhysicalDevice, device_id)
    if device is None:
        raise HTTPException(404, "Устройство не найдено")
    return enrich_devices([device], session)[0]


@router.get("/{device_id}/deletion-preview")
def device_deletion_preview(device_id: str, session: Session = Depends(get_db)):
    """Что произойдёт при удалении устройства: delete — удалится вместе с ним, detach — останется, но потеряет ссылку на него,
    blockers — мешает удалению (ВМ, контейнеры, размещение ИС); can_delete — blockers пуст. Только чтение."""
    return preview(DEVICE, device_id, session)


@router.post("/{device_id}/dependents")
def resolve_dependents(device_id: str, payload: DeviceDependentsResolve, session: Session = Depends(get_db)):
    """Перенести выбранные ВМ, контейнеры и размещения ИС этого устройства на другое устройство (action=move) или отвязать их
    (action=unbind) — то, что мешает удалению устройства. Записи остаются в реестре; отвязанные видны в проверке данных."""
    data = payload.model_dump()
    data["target_id"] = data.pop("target_device_id")
    return resolve_host_dependents("devices", device_id, data, session)


@router.delete("/{device_id}")
def delete_device(device_id: str, plan_token: str | None = Query(None, max_length=64), session: Session = Depends(get_db)):
    """Удаляет устройство вместе с портами, подинтерфейсами, IP, открытыми портами, VLAN, группами, подключениями портов, ПО и
    членством в стеке и доменах VLAN (список — в deletion-preview). 409, если устройство занято ВМ, контейнерами или ИС."""
    return remove(DEVICE, device_id, session, plan_token)
