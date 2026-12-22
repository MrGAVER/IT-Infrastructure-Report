"""Подписи и форматы значений, общие для листов отчёта: склейка значений, ОС, открытые порты, число портов по типам."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any, TypeVar

from .data import ReportData


_Record = TypeVar("_Record")


def lookup(registry: Mapping[str, _Record], key: str | None) -> _Record | None:
    """Запись справочника по необязательному внешнему ключу: ключ не задан (None) или записи нет — None."""
    return registry.get(key) if key is not None else None


def join_values(values: Iterable[Any]) -> str:
    result: list[str] = []
    for value in values:
        if value is None:
            continue
        value = str(value).strip()
        if value and value not in result:
            result.append(value)
    return "; ".join(result)


def os_label(obj: Any) -> str:
    """Полное наименование версии ОС/среды: "Имя Версия" без разделителя ";" между ними.

    join_values() рассчитан на список из произвольного числа элементов и разделяет их
    через "; " — уместно для перечней (VLAN, IP и т.п.), но для пары "имя + версия"
    даёт нечитаемое "Huawei iBMC; 6.73" вместо "Huawei iBMC 6.73". Здесь имя и версия
    всегда ровно два компонента одного значения, поэтому склеиваются пробелом.
    """
    if not obj:
        return ""
    name = (getattr(obj, "name", None) or "").strip()
    version = (getattr(obj, "version", None) or "").strip()
    if name and version:
        return f"{name} {version}"
    return name or version


def open_port_label(p: Any, d: ReportData) -> str:
    """Текст одного открытого порта для отчёта: 'TCP/443 HTTPS Описание порта'. port/protocol_type
    больше не колонки OpenPort (см. models/, миграция b7f2c1e5a904) — резолвятся join'ом к
    protocol_port_catalogs по protocol_catalog_id при каждом построении отчёта, поэтому правка
    записи справочника отражается на уже созданных портах сразу. Общий хелпер для Листа 3
    (_port_open_info в connection_row_values_list) и Листа 4 (vm_row_values), чтобы формат строки
    не разъезжался между ними."""
    cat = d.protocol_catalog.get(p.protocol_catalog_id)
    port = cat.port if cat else None
    proto = cat.protocol_type if cat else None
    return join_values([f"{p.transport_protocol}/{port}" if port else p.transport_protocol, proto, p.description])


def open_ports_by_number(ports: Iterable[Any], d: ReportData) -> list[Any]:
    """Открытые порты владельца по возрастанию номера порта (при равенстве — по транспорту), порты
    без записи справочника — в конце. Порядок записей в БД для этого использовать нельзя: порты ВМ
    обновляются на месте (sync_vm_open_ports), а не пересоздаются при каждом сохранении формы, так
    что порядок вставки перестал совпадать с порядком номеров."""

    def sort_key(p: Any) -> tuple[bool, Any, str]:
        cat = d.protocol_catalog.get(p.protocol_catalog_id)
        return (cat is None, cat.port if cat else 0, p.transport_protocol or "")

    return sorted(ports, key=sort_key)


def interface_port_count_label(ifaces: Iterable[Any], interface_types: Mapping[str, Any]) -> str:
    """Число портов, сгруппированное по типу интерфейса, одной строкой: например, «10 RJ45 + 4 SFP»."""
    counts: Counter[str] = Counter()
    for iface in ifaces:
        it = interface_types.get(iface.interface_type_id)
        name = it.name if it else "Без типа"
        counts[name] += 1
    return " + ".join(f"{count} {name}" for name, count in sorted(counts.items(), key=lambda x: x[0].casefold()))


def yes_no(flag: object) -> str:
    return "Да" if flag else "Нет"


OS_LABEL_REGULAR = "ОС"


OS_LABEL_EMBEDDED = "Встроенная ОС"


def device_os_label(device: Any, d: ReportData) -> str:
    """ОС физического устройства для столбцов листов 2 и 3 («Версия ОС…», «Наименование и версия ОС…»).

    Берутся поля устройства «Операционная система» (operating_system_id) и «Встроенная ОС» (embedded_os_id). Заполнено одно — в ячейке
    только оно, без пометки. Заполнены оба одновременно — оба через «; » с пометками «ОС» и «Встроенная ОС», чтобы было видно, какая
    из двух чья. Не заполнено ни одно — пусто.

    Примеры: «Cisco IOS 15.2»; «ОС: VMware ESXi 7.0; Встроенная ОС: HPE iLO 4 2.82»."""
    regular = os_label(d.operating_systems.get(device.operating_system_id))
    embedded = os_label(d.embedded_os.get(device.embedded_os_id))
    if regular and embedded:
        return f"{OS_LABEL_REGULAR}: {regular}; {OS_LABEL_EMBEDDED}: {embedded}"
    return regular or embedded
