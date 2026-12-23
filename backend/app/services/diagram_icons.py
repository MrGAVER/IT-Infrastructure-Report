"""
Дескриптор иконки узла диаграммы топологии сети (ТЗ, раздел 4.3). Иконка ВЫЧИСЛЯЕТСЯ, а не
выбирается из готового набора — так автоматически покрывается любое сочетание категории/
производителя/модели/числа портов без необходимости рисовать иконку под каждую новую модель
оборудования вручную. Дескриптор — единственный источник правды для всех четырёх мест отрисовки
(интерактивный канвас на фронтенде, экспорт .svg/.drawio/.vsdx на бэкенде).

Реальные товарные знаки/логотипы не воспроизводятся — только текстовая подпись производителя/
модели и цвет категории (см. manufacturer_label/model_label ниже).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from defusedxml import ElementTree as SafeET
from fastapi import HTTPException

from ..constants import MAX_CUSTOM_ICON_SVG_LENGTH, MAX_SVG_DEPTH, MAX_SVG_NODES, MAX_SVG_USE_ELEMENTS
from ..models import DeviceCategory, DeviceModel, DeviceType, DiagramIcon, Manufacturer, PhysicalDevice

MAX_PORT_TICKS = 32
DEFAULT_SHAPE = "generic"
DEFAULT_COLOR = "#9aa0a6"  # "default нейтральный серый" (раздел 4.3 ТЗ)

# Иконка категории поверх прямоугольника узла — не силуэт конкретного устройства/бренда (раздел
# 4.3 ТЗ: "реальные товарные знаки/логотипы не воспроизводятся"), а обобщённый, отраслевой символ
# того типа, каким его рисуют сетевые инженеры на любой схеме топологии (коммутатор — корпус с
# портами, маршрутизатор — компас из стрелок, файрвол — кирпичная стена и т.д.) — не оригинальная
# иконка конкретного производителя. Раньше это был один плоский <path> малого размера (Фаза 2, п.2
# плана доработок экспорта диаграмм) — по итогам Фазы 3 (находка №5, "кастомные SVG-иконки")
# переработан в полноценный, узнаваемый значок: несколько примитивов (rect/circle/path) БЕЗ
# жёсткого fill/stroke на дочерних элементах — оба наследуются от обёртки (тот же приём, что и у
# custom-иконок, см. svg_markup ниже), чтобы один и тот же фрагмент разметки одинаково работал и
# белым по цветной заливке узла, и тёмным на светлом фоне легенды (Фаза 3, п.1). Координаты — в
# системе viewBox "0 0 24 24" (см. GLYPH_VIEWBOX); фронтенд отрисовывает эту же разметку без
# изменений (см. DiagramDeviceNode.vue).
# fmt: off
# Разметка разбита по элементам SVG и не пересобирается форматтером: при line-length = 400 `ruff format` склеивал её в строки до 397
# символов. Склейка кусков даёт ту же строку, что и раньше — это проверяет test_diagram_icon_glyph_source.py.
SHAPE_GLYPHS: dict[str, str] = {
    "server": (
        '<rect x="4" y="2" width="16" height="20" rx="1.4" fill="none" stroke="currentColor" stroke-width="1.6"/>'
        '<path d="M4 9h16M4 16h16" stroke="currentColor" stroke-width="1.4"/>'
        '<circle cx="7.2" cy="5.5" r="1"/>'
        '<circle cx="7.2" cy="12.5" r="1"/>'
        '<circle cx="7.2" cy="19.2" r="1"/>'
        '<path d="M11 5.5h6M11 12.5h6M11 19.2h6" stroke="currentColor" stroke-width="1.1" stroke-linecap="round"/>'
    ),
    # switch_l2/switch_l3/router появились позже (см. диаграмма-графа "Пункт 5 правки"): до этого
    # L2/L3-коммутаторы получали общий 'switch' (три порта), маршрутизатор — 'generic' (ромб)
    # вместе с точками Wi-Fi/GSM-модемами. 'switch' — общий сейчас неиспользуемый (не назначается
    # ни одной категорией напрямую, см. resolve_category_style) фолбэк-алиас на switch_l2, на
    # случай если какая-то будущая категория укажет ровно "switch": корпус с портами и стрелками
    # переключения кадров — тот же символ, что и у switch_l2. switch_l3 — то же самое плюс
    # треугольная "крыша" сверху (маршрутизация поверх коммутации). router — круг со спицами-
    # стрелками на все 4 стороны (компас) — устоявшийся в сетевых схемах символ маршрутизатора,
    # визуально не похожий ни на один из значков коммутаторов.
    "switch_l2": (
        '<rect x="2" y="6" width="20" height="9" rx="1.4" fill="none" stroke="currentColor" stroke-width="1.6"/>'
        '<path d="M5.5 15v3.2M9.5 15v3.2M14.5 15v3.2M18.5 15v3.2" stroke="currentColor" stroke-width="1.4"/>'
        '<path d="M6.5 10.5h4.5M9.5 8.8l1.7 1.7-1.7 1.7" stroke="currentColor" stroke-width="1.2" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M17.5 10.5h-4.5M14.5 8.8l-1.7 1.7 1.7 1.7" stroke="currentColor" stroke-width="1.2" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
    ),
    "switch_l3": (
        '<rect x="2" y="9" width="20" height="9" rx="1.4" fill="none" stroke="currentColor" stroke-width="1.6"/>'
        '<path d="M5.5 18v3.2M9.5 18v3.2M14.5 18v3.2M18.5 18v3.2" stroke="currentColor" stroke-width="1.4"/>'
        '<path d="M6.5 13.5h4.5M9.5 11.8l1.7 1.7-1.7 1.7" stroke="currentColor" stroke-width="1.2" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M17.5 13.5h-4.5M14.5 11.8l-1.7 1.7 1.7 1.7" stroke="currentColor" stroke-width="1.2" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M12 1.5 15 6.5H9z"/>'
    ),
    "router": (
        '<circle cx="12" cy="12" r="6.5" fill="none" stroke="currentColor" stroke-width="1.6"/>'
        '<path d="M12 2.2v3.3M12 18.5v3.3M2.2 12h3.3M18.5 12h3.3" stroke="currentColor" stroke-width="1.6" fill="none"/>'
        '<path d="M12 1.2 10.6 4h2.8zM12 22.8 10.6 20h2.8zM1.2 12 4 10.6v2.8zM22.8 12 20 10.6v2.8z"/>'
    ),
    "firewall": (
        '<rect x="2" y="3" width="20" height="18" rx="1" fill="none" stroke="currentColor" stroke-width="1.6"/>'
        '<path d="M2 8h20M2 13h20M2 18h20M7 3v5M12 8v5M17 3v5M7 13v5M17 13v5M12 18v3" stroke="currentColor" '
        'stroke-width="1.3"/>'
    ),
    "workstation": (
        '<rect x="2" y="3" width="20" height="13" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/>'
        '<path d="M9 20.5h6M12 16v4.5M6 19.5h12" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" fill="none"/>'
    ),
    "peripheral": (
        '<rect x="3" y="8" width="18" height="9" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/>'
        '<path d="M6 8V4h12v4" fill="none" stroke="currentColor" stroke-width="1.6"/>'
        '<rect x="7" y="17" width="10" height="5" fill="none" stroke="currentColor" stroke-width="1.4"/>'
        '<circle cx="17.5" cy="11" r="0.9"/>'
    ),
    "generic": '<path d="M12 2 22 12 12 22 2 12z" fill="none" stroke="currentColor" stroke-width="1.6"/>',
}
# fmt: on
# "switch" (без L2/L3) — для обратной совместимости со старыми записями категорий (тип
# DiagramIconShape на фронтенде до сих пор допускает это значение) — тот же символ, что и у
# switch_l2, см. комментарий выше про происхождение switch_l2/switch_l3/router.
SHAPE_GLYPHS["switch"] = SHAPE_GLYPHS["switch_l2"]
GLYPH_VIEWBOX = (24, 24)  # ширина, высота системы координат SHAPE_GLYPHS-разметки

# Цвет и форма категории хранятся как произвольные строки (DeviceCategory.diagram_color/diagram_shape), а попадают в
# разметку экспорта: .svg (атрибут fill), .drawio (стиль fillColor=…; «;» подставил бы чужие параметры стиля), .vsdx и
# в JSON графа. Допустимые значения проверяются при записи (services/crud/validators.py), а при чтении любое другое
# значение (уже сохранённое «грязное» или записанное мимо API) заменяется значением по умолчанию — ничего из данных
# не должно доходить до разметки как есть.
_HEX_COLOR = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})")


def is_hex_color(value) -> bool:
    """Строка вида #RGB или #RRGGBB (fullmatch: перевод строки в конце, который пропустил бы `$`, не допускается)."""
    return isinstance(value, str) and _HEX_COLOR.fullmatch(value) is not None


def safe_color(value, default: str = DEFAULT_COLOR) -> str:
    return value if is_hex_color(value) else default


def safe_shape(value, default: str = DEFAULT_SHAPE) -> str:
    return value if isinstance(value, str) and value in SHAPE_GLYPHS else default


# DiagramIcon.svg_markup попадает и в экспортируемый .svg (services/diagram_export/), и во фронтенд
# через v-html (DiagramDeviceNode.vue, DeviceIconPicker.vue). SVG — исполняемый формат: <script>,
# <foreignObject> (произвольный HTML), обработчики событий (onload, onerror…), анимация атрибутов
# (<set>/<animate> подставляют javascript:-ссылку) и внешние ссылки выполняются или грузятся в браузере
# при рендеринге. Пользователь с правом на каталог иконок мог бы разместить payload, который сработает у
# ЛЮБОГО, кто откроет диаграмму: скрипт страницы не прочтёт HttpOnly-cookie сессии, но выполнит запросы от имени открывшего (в том
# числе администратора) и прочитает данные реестра.
#
# Раньше проверка была чёрным списком по регулярному выражению и обходилась:
# <s:script> с префиксом пространства имён, javascript: через HTML-сущность (&#106;avascript:), SMIL-
# анимация href. Теперь — белый список: разметка разбирается как XML (defusedxml: DTD и сущности
# запрещены), допускаются только перечисленные графические теги, а из атрибутов отвергаются обработчики
# on*, любые ссылки не на элемент внутри самого документа (#id), url(...) не на #id и исполняемые схемы javascript:/vbscript:/expression(
# (после удаления служебных символов — см. _has_script_scheme; слово «script» само по себе, как в id="description", допустимо).
#
# Цена: иконки из внешних редакторов с метаданными (inkscape:/sodipodi:), <style>, <image> и <a> не
# проходят — их нужно очистить перед загрузкой; сообщение об ошибке называет проблемный тег. Атрибут style тоже
# не принимается (клиент вырезает его при отрисовке — цвет задаётся fill/stroke), см. _check_attribute.
_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"
_ALLOWED_SVG_TAGS = frozenset(
    {
        "svg",
        "g",
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "defs",
        "lineargradient",
        "radialgradient",
        "stop",
        "clippath",
        "mask",
        "symbol",
        "use",
        "text",
        "tspan",
        "title",
        "desc",
    }
)
_XML_DECLARATION = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
_CSS_URL = re.compile(r"url\s*\(\s*(['\"]?)\s*([^)'\"]*)", re.IGNORECASE)
# Служебные символы и пробелы, которые браузер выбрасывает внутри схемы URL: `java\nscript:` и `JaVa\tScRiPt:` — это `javascript:`.
_URL_IGNORED_CHARS = re.compile(r"[\x00-\x20]+")
_EXECUTABLE_MARKERS = ("javascript:", "vbscript:", "expression(")


def _local_name(qualified: str) -> str:
    return qualified.rsplit("}", 1)[-1].lower()


def _reject(message: str) -> HTTPException:
    return HTTPException(422, f"Недопустимое содержимое SVG: {message}")


def _has_script_scheme(value: str) -> bool:
    """Значение содержит исполняемую схему (javascript:, vbscript:) или CSS-выражение expression(…).

    Сравнение идёт после удаления служебных символов и пробелов и без учёта регистра: так схему не спрятать переводом строки или
    табуляцией внутри слова. Просто слово «script» (`id="description"`, `aria-label="Transcript"`) — не схема и не отвергается: опасные
    места закрыты отдельно (белый список тегов, запрет on*, style, href только на #id, url() только на #id)."""
    compact = _URL_IGNORED_CHARS.sub("", value).lower()
    return any(marker in compact for marker in _EXECUTABLE_MARKERS)


def _check_attribute(tag: str, qualified_name: str, value: str) -> None:
    name = _local_name(qualified_name)
    lowered = value.strip().lower()
    if name.startswith("on"):
        raise _reject(f"обработчик событий «{name}» в теге «{tag}» запрещён")
    if name == "style":
        # Клиент (frontend-vue/src/utils/sanitizeSvg.ts) вырезает style целиком; без этой проверки иконка со style сохранялась бы и
        # отрисовывалась иначе, чем ожидал автор. Проверка выполняется только при записи (validate_svg_markup вызывается
        # валидатором создания/изменения иконки): уже сохранённые иконки при чтении и экспорте не отвергаются.
        raise _reject(f"атрибут «style» в теге «{tag}» не поддерживается — задайте цвет отдельными атрибутами fill и stroke")
    if name == "href" and not lowered.startswith("#"):
        raise _reject(f"ссылка «{name}» в теге «{tag}» может указывать только на элемент документа (#id)")
    if _has_script_scheme(value):
        problem = "содержит ссылку с исполняемой схемой (javascript:, vbscript:) или выражение expression()"
        raise _reject(f"атрибут «{name}» тега «{tag}» {problem}")
    for _quote, target in _CSS_URL.findall(value):
        if not target.strip().startswith("#"):
            raise _reject(f"url() в атрибуте «{name}» тега «{tag}» может указывать только на #id")


def _parse_svg_fragment(svg_markup: str) -> Any:
    """Разбирает полный <svg> или голый фрагмент, обёрнутый в корень с пространствами имён SVG и xlink; ошибка разбора — 422."""
    body = _XML_DECLARATION.sub("", svg_markup, count=1)
    try:
        return SafeET.fromstring(f'<root xmlns="{_SVG_NS}" xmlns:xlink="{_XLINK_NS}">{body}</root>')
    except Exception as exc:  # defusedxml бросает разные типы (ParseError, EntitiesForbidden, DTDForbidden…)
        raise HTTPException(422, "Недопустимое содержимое SVG: разметка не является корректным XML без DTD и сущностей") from exc


def validate_svg_markup(svg_markup: str | None) -> None:
    """Бросает HTTPException(422), если svg_markup не является корректным XML или содержит что-либо
    кроме разрешённых графических тегов и безопасных атрибутов (см. комментарий выше). Вызывается при
    создании/обновлении DiagramIcon через generic CRUD (services/crud/:_RESOURCE_VALIDATORS) — до
    сохранения в БД, а не только на фронтенде, где проверку легко обойти прямым запросом к API.

    Принимает как полный <svg>…</svg>, так и голый фрагмент из нескольких элементов (он оборачивается
    в корневой элемент с пространствами имён SVG и xlink).

    Размер ограничен до разбора и после него: длина не больше MAX_CUSTOM_ICON_SVG_LENGTH, вложенность не больше
    MAX_SVG_DEPTH уровней (<svg> — первый), элементов не больше MAX_SVG_NODES. Стоимость отрисовки ограничивают две проверки
    ссылок (_check_use_references): <use> не больше MAX_SVG_USE_ELEMENTS и цель <use> не содержит других <use> — иначе короткая
    цепочка <use> → <g> с <use> разворачивается в миллионы отрисованных элементов.

    Пример вызова:
        validate_svg_markup('<svg><rect width="10" height="10"/></svg>')  # OK, не бросает
        validate_svg_markup('<svg onload="alert(1)"></svg>')  # HTTPException(422)
    """
    if not svg_markup or not svg_markup.strip():
        return
    if len(svg_markup) > MAX_CUSTOM_ICON_SVG_LENGTH:  # до разбора: слишком длинную разметку не тратим время парсить
        raise _reject(f"размер превышает допустимый предел ({MAX_CUSTOM_ICON_SVG_LENGTH // 1024} К символов)")
    root = _parse_svg_fragment(svg_markup)
    _check_tree(root)
    _check_use_references(root)


def _check_tree(root: Any) -> None:
    """Размер и состав дерева: вложенность, число элементов, разрешённые теги и атрибуты каждого элемента.

    Обход без рекурсии — глубину считаем сами: у корня-обёртки глубина 0, у элементов пользователя — с 1. Дети кладутся в стек в обратном
    порядке, чтобы элементы шли в порядке документа и сообщение называло первое нарушение, как и при root.iter()."""
    nodes = 0
    stack = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        if element is not root:
            nodes += 1
            if depth > MAX_SVG_DEPTH:
                raise _reject(f"вложенность элементов превышает {MAX_SVG_DEPTH} уровней")
            if nodes > MAX_SVG_NODES:
                raise _reject(f"элементов больше {MAX_SVG_NODES}")
            _check_element(element)
        stack.extend((child, depth + 1) for child in reversed(element))


def _check_element(element: Any) -> None:
    """Один элемент: тег из пространства имён SVG и белого списка, атрибуты по правилам _check_attribute. Комментарии и инструкции
    обработки не проверяются."""
    if not isinstance(element.tag, str):
        return
    namespace = element.tag[1:].split("}", 1)[0] if element.tag.startswith("{") else ""
    tag = _local_name(element.tag)
    if namespace != _SVG_NS or tag not in _ALLOWED_SVG_TAGS:
        raise _reject(f"тег «{tag}» не разрешён")
    for attribute, value in element.attrib.items():
        _check_attribute(tag, attribute, value)


def _is_use(element: Any) -> bool:
    return isinstance(element.tag, str) and _local_name(element.tag) == "use"


def _check_use_references(root: Any) -> None:
    """`<use>` не размножает иконку по цепочке: их не больше MAX_SVG_USE_ELEMENTS, и ни один не ссылается на элемент, внутри которого
    (или которым и является) есть другой `<use>`. Тогда каждый `<use>` рисует поддерево без ссылок, и стоимость отрисовки не больше
    MAX_SVG_USE_ELEMENTS × MAX_SVG_NODES элементов, а не степень. Элементы с одним id проверяются все: браузер берёт первый из них, а
    какой именно — решает порядок в документе, а не проверка."""
    uses = [element for element in root.iter() if _is_use(element)]
    if len(uses) > MAX_SVG_USE_ELEMENTS:
        raise _reject(f"элементов <use> больше {MAX_SVG_USE_ELEMENTS}")
    if not uses:
        return
    targets_by_id = _elements_by_id(root)
    for use in uses:
        target_id = _use_target_id(use)
        if target_id is not None and any(_contains_use(target) for target in targets_by_id.get(target_id, [])):
            raise _reject("<use> не может ссылаться на элемент, содержащий другой <use>")


def _use_target_id(use: Any) -> str | None:
    """id элемента, на который ссылается `<use>` (href или xlink:href вида «#id»); None — ссылка не на элемент этой иконки."""
    reference = (use.get("href") or use.get(f"{{{_XLINK_NS}}}href") or "").strip()
    return reference[1:] if reference.startswith("#") else None


def _elements_by_id(root: Any) -> dict[str, list[Any]]:
    """Элементы по значению id; с одинаковым id их может быть несколько — в документе порядка, как их видит браузер."""
    by_id: dict[str, list[Any]] = {}
    for element in root.iter():
        if isinstance(element.tag, str) and element.get("id"):
            by_id.setdefault(element.get("id"), []).append(element)
    return by_id


def _contains_use(element: Any) -> bool:
    """Сам элемент или кто-то из его потомков — `<use>`."""
    return any(_is_use(descendant) for descendant in element.iter())


def has_use_amplification(svg_markup: str) -> bool:
    """Иконка нарушает правила `<use>` (число, цепочки), то есть размножается при отрисовке. Для кода, который читает уже сохранённые
    иконки (экспорт диаграммы): запись такую иконку отвергает, но она могла быть сохранена раньше. Разметку, которую не удалось разобрать,
    эта проверка не трогает — для неё остаётся прежнее поведение читателя."""
    try:
        root = _parse_svg_fragment(svg_markup)
    except HTTPException:
        return False
    try:
        _check_use_references(root)
    except HTTPException:
        return True
    return False


@dataclass(frozen=True)
class IconLookups:
    """Общие словари подстановки id -> объект, единожды собранные вызывающим кодом (сервис
    построения графа, см. services/diagram_graph.py) для ВСЕХ узлов диаграммы разом — без
    N+1 запроса на каждое устройство при построении графа."""

    device_types_by_id: dict[str, DeviceType] = field(default_factory=dict)
    categories_by_id: dict[str, DeviceCategory] = field(default_factory=dict)
    manufacturers_by_id: dict[str, Manufacturer] = field(default_factory=dict)
    models_by_id: dict[str, DeviceModel] = field(default_factory=dict)
    icons_by_id: dict[str, DiagramIcon] = field(default_factory=dict)


def resolve_category_style(category: Optional[DeviceCategory], categories_by_id: dict[str, DeviceCategory]) -> tuple[str, str]:
    """Подъём по иерархии DeviceCategory.parent_id до ближайшего предка (включительно) с
    непустым diagram_shape/diagram_color (раздел 4.1/4.3 ТЗ). shape и color разрешаются
    НЕЗАВИСИМО друг от друга — у промежуточной категории может быть задан только один из двух
    (напр. "Коммутаторы" задаёт shape, а color наследует от родителя "Сетевая инфраструктура").
    `seen` защищает от зацикливания на случай повреждённых данных (parent_id по кругу)."""
    shape: Optional[str] = None
    color: Optional[str] = None
    node = category
    seen: set[str] = set()
    while node is not None and node.id not in seen:
        seen.add(node.id)
        if shape is None and node.diagram_shape:
            shape = node.diagram_shape
        if color is None and node.diagram_color:
            color = node.diagram_color
        if shape is not None and color is not None:
            break
        node = categories_by_id.get(node.parent_id) if node.parent_id else None
    return safe_shape(shape), safe_color(color)


def port_ticks_for_count(interface_count: int) -> tuple[int, Optional[int]]:
    """Раздел 4.3 ТЗ: при количестве интерфейсов больше MAX_PORT_TICKS отрисовываются
    MAX_PORT_TICKS засечек и общее число — числовым бейджем +N рядом (чтобы SVG не раздувался на
    устройствах с сотнями портов). Возвращает (число засечек к отрисовке, overflow либо None)."""
    if interface_count < 0:
        raise ValueError("interface_count не может быть отрицательным")
    if interface_count <= MAX_PORT_TICKS:
        return interface_count, None
    return MAX_PORT_TICKS, interface_count - MAX_PORT_TICKS


def resolve_custom_icon(device: PhysicalDevice, model: Optional[DeviceModel], icons_by_id: dict[str, DiagramIcon]) -> Optional[DiagramIcon]:
    """Раздел 4.3 ТЗ, приоритет ручного переопределения по убыванию:
    1. PhysicalDevice.diagram_icon_id — своя иконка для конкретного устройства.
    2. DeviceModel.diagram_icon_id — своя иконка сразу для всех устройств этой модели.
    Ссылка на несуществующую/удалённую иконку молча игнорируется (падать в дескрипторе иконки
    не тот уровень, где стоит валить построение всего графа) — итог просто откатывается на
    автогенерацию, как если бы переопределения не было."""
    if device.diagram_icon_id and device.diagram_icon_id in icons_by_id:
        return icons_by_id[device.diagram_icon_id]
    if model is not None and model.diagram_icon_id and model.diagram_icon_id in icons_by_id:
        return icons_by_id[model.diagram_icon_id]
    return None


def build_device_icon(device: PhysicalDevice, interface_count: int, lookups: IconLookups) -> dict:
    """Собирает icon-часть контракта узла-устройства (раздел 4.4 ТЗ): либо
    {"mode": "custom", "svg_markup": ...}, либо
    {"mode": "generated", "shape":..., "color":..., "port_ticks":..., "manufacturer_label":...,
    "model_label":...}.

    Пример вызова (lookups собирает services/diagram_graph.py одним проходом по всем узлам):
        icon = build_device_icon(device, interface_count=len(device_interfaces), lookups=lookups)
    """
    model = lookups.models_by_id.get(device.model_id) if device.model_id else None
    custom_icon = resolve_custom_icon(device, model, lookups.icons_by_id)
    if custom_icon is not None:
        return {"mode": "custom", "svg_markup": custom_icon.svg_markup}

    device_type = lookups.device_types_by_id.get(device.device_type_id)
    category = lookups.categories_by_id.get(device_type.category_id) if device_type else None
    shape, color = resolve_category_style(category, lookups.categories_by_id)

    descriptor = {"mode": "generated", "shape": shape, "color": color}
    descriptor["glyph"] = SHAPE_GLYPHS.get(shape, SHAPE_GLYPHS[DEFAULT_SHAPE])
    # Раньше засечки считались только при shape == "switch" — на канвасе от этого страдали
    # многопортовые устройства ЛЮБОЙ другой формы (сервер с несколькими NIC, файрвол с WAN/LAN/
    # DMZ): все их подключения анкерились к единственному Handle узла и визуально сливались в
    # одну точку. Засечка — это факт о числе интерфейсов устройства, а не о его форме, поэтому
    # считаем её для любого сгенерированного значка (см. GraphContext.device_supports_port_index
    # в services/diagram_graph.py, где это используется при построении рёбер).
    port_ticks, port_overflow = port_ticks_for_count(interface_count)
    descriptor["port_ticks"] = port_ticks
    if port_overflow:
        descriptor["port_overflow"] = port_overflow

    manufacturer = lookups.manufacturers_by_id.get(device.manufacturer_id) if device.manufacturer_id else None
    descriptor["manufacturer_label"] = manufacturer.name if manufacturer else ""
    descriptor["model_label"] = model.model if model else ""
    return descriptor
