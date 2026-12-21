"""Код-ревью 2.166.1, п. 3: построение диаграммы не перечитывает реестр, пока он не менялся; ответы API сжимаются.

Замер на синтетическом реестре (2000 устройств × 24 порта): `GraphContext` грузил около 0,8 с, весь граф — до 1,1 с на КАЖДОЕ открытие
или экспорт диаграммы. Теперь:
* `GraphContext` — контейнер данных без ввода-вывода, загрузка — фабрика `GraphContext.load(session)`;
* `services/registry_revision.py` считает фиксации (commit) любых сессий процесса; граф для чтения (GET диаграммы, экспорт) кэшируется
  по ключу (диаграмма, раскладка, ревизия) и сбрасывается любой фиксацией;
* JSON-ответы GET /api/v1/* сжимаются gzip (кроме /auth, скачивания и экспорта).

Запуск: pytest backend/tests/test_review_2166_graph_cache.py -v
"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import select, update

from app.models import Building, DeviceInterface, DeviceType, PhysicalDevice, SavedDiagram
from app.services import diagram_graph, registry_revision
from app.services.diagram_export import export_drawio, export_svg
from app.services.diagram_graph import GraphContext, build_graph, build_graph_cached
from app.services.gzip_responses import is_compressible_path

API = "/api/v1/diagrams"


def _device(db_session, name: str) -> PhysicalDevice:
    server_type = db_session.query(DeviceType).filter_by(name="Сервер").one()
    device = PhysicalDevice(device_type_id=server_type.id, serial_number=f"SN-{name}", system_name=name)
    db_session.add(device)
    db_session.commit()
    return device


@pytest.fixture
def diagram(client, db_session):  # client: засевает справочники (типы устройств)
    row = SavedDiagram(name="Кэш графа", scope_filter="{}", group_by="building", collapse_threshold=50)
    db_session.add(row)
    db_session.commit()
    return row


def _node_names(graph: dict) -> set[str]:
    return {node["label"] if "label" in node else node["id"] for node in graph["nodes"]}


# --- Ревизия реестра -----------------------------------------------------------------------------------------------------


def test_every_commit_advances_the_revision(db_session):
    before = registry_revision.registry_revision()
    db_session.add(Building(name="Здание ревизии"))
    db_session.commit()
    assert registry_revision.registry_revision() > before


def test_a_read_only_session_and_a_rollback_leave_the_revision_alone(db_session):
    before = registry_revision.registry_revision()
    db_session.execute(select(Building)).all()
    db_session.rollback()
    db_session.add(Building(name="Откатим"))
    db_session.flush()
    db_session.rollback()
    assert registry_revision.registry_revision() == before


# --- GraphContext без ввода-вывода ---------------------------------------------------------------------------------------


def test_an_empty_context_is_built_without_a_session():
    ctx = GraphContext()
    assert ctx.devices == {} and ctx.connections == [] and ctx.interface_count("nope") == 0
    assert ctx.device_vlan_ids("nope") == set() and ctx.management_vlan_id("nope") is None


def test_load_reads_the_registry_into_the_context(client, db_session):
    device = _device(db_session, "ctx-1")
    db_session.add(DeviceInterface(physical_device_id=device.id, name="Gi1/0/1"))
    db_session.commit()

    ctx = GraphContext.load(db_session)

    assert device.id in ctx.devices
    assert [i.name for i in ctx.interfaces_by_device[device.id]] == ["Gi1/0/1"]
    assert ctx.interface_count(device.id) == 1


# --- Кэш графа -----------------------------------------------------------------------------------------------------------


def _table_reads(statements: list[str], start: int, table: str) -> int:
    return sum(1 for text in statements[start:] if text.lstrip().upper().startswith("SELECT") and f"FROM {table}" in text)


def test_a_repeated_read_is_served_from_the_cache_without_touching_the_registry(db_session, diagram, sql_log):
    _device(db_session, "cache-1")
    first = build_graph_cached(db_session, diagram)
    start = len(sql_log)

    second = build_graph_cached(db_session, diagram)

    assert second == first
    assert second is not first  # кэш отдаёт копию, а не общий изменяемый объект
    assert _table_reads(sql_log, start, "physical_devices") == 0
    assert _table_reads(sql_log, start, "device_interfaces") == 0


def test_a_commit_invalidates_the_cache_and_the_new_graph_sees_the_change(db_session, diagram):
    _device(db_session, "before-commit")
    before = build_graph_cached(db_session, diagram)
    assert len(before["nodes"]) == len(build_graph(db_session, diagram, persist=False)["nodes"])

    _device(db_session, "after-commit")
    after = build_graph_cached(db_session, diagram)

    assert after is not before
    assert len(after["nodes"]) == len(before["nodes"]) + 1


def test_the_cached_graph_equals_a_fresh_one(db_session, diagram):
    _device(db_session, "same-1")
    _device(db_session, "same-2")
    assert build_graph_cached(db_session, diagram) == build_graph(db_session, diagram, persist=False)


def test_the_key_includes_the_saved_layout(db_session, diagram):
    device = _device(db_session, "layout-1")
    default = build_graph_cached(db_session, diagram)
    moved = build_graph_cached(db_session, diagram, node_positions={device.id: {"x": 7, "y": 9}})

    position = next(node for node in moved["nodes"] if node["id"] == device.id)
    assert (position["x"], position["y"]) == (7, 9)
    assert next(node for node in default["nodes"] if node["id"] == device.id)["x"] != 7


def test_pending_changes_in_the_session_bypass_the_cache(db_session, diagram):
    _device(db_session, "pending-1")
    cached = build_graph_cached(db_session, diagram)
    server_type = db_session.query(DeviceType).filter_by(name="Сервер").one()
    db_session.add(PhysicalDevice(device_type_id=server_type.id, serial_number="SN-pending-2", system_name="pending-2"))
    db_session.flush()  # не зафиксировано: ревизия прежняя, но граф обязан увидеть запись своей же сессии

    fresh = build_graph_cached(db_session, diagram)

    assert fresh is not cached
    db_session.rollback()


def test_a_core_update_without_commit_also_bypasses_the_cache(db_session, diagram):
    device = _device(db_session, "core-1")
    cached = build_graph_cached(db_session, diagram)
    db_session.execute(update(PhysicalDevice).where(PhysicalDevice.id == device.id).values(system_name="core-renamed"))

    fresh = build_graph_cached(db_session, diagram)

    assert fresh is not cached
    assert any(node["label"] == "core-renamed" for node in fresh["nodes"])
    db_session.rollback()
    assert not registry_revision.has_uncommitted_writes(db_session)


def test_the_uncommitted_flag_is_cleared_by_a_commit(db_session, diagram):
    _device(db_session, "flag-1")
    db_session.add(Building(name="Здание флага"))
    db_session.flush()
    assert registry_revision.has_uncommitted_writes(db_session)
    db_session.commit()
    assert not registry_revision.has_uncommitted_writes(db_session)


def test_consumers_do_not_mutate_the_shared_graph(db_session, diagram):
    _device(db_session, "shared-1")
    graph = build_graph_cached(db_session, diagram)
    snapshot = copy.deepcopy(graph)

    export_svg(graph)
    export_drawio(graph)

    assert graph == snapshot


def test_a_caller_that_mutates_the_graph_does_not_affect_the_next_reader(db_session, diagram):
    """Кэш хранит неизменяемый снимок, а не объект, который читатели делят между собой: случайный `sort()` или новое поле в одном
    из вызывающих мест не портит ответы остальным запросам до следующей фиксации."""
    _device(db_session, "mutate-b")
    _device(db_session, "mutate-a")
    pristine = build_graph(db_session, diagram, persist=False)

    first = build_graph_cached(db_session, diagram)  # промах: граф строится и кладётся в кэш
    first["nodes"].sort(key=lambda node: node["id"], reverse=True)
    first["nodes"][0]["label"] = "испорчено"
    first["extra"] = True
    first["edges"].clear()

    second = build_graph_cached(db_session, diagram)  # попадание
    assert second == pristine
    second["nodes"].clear()
    second["nodes"].append({"id": "x"})

    assert build_graph_cached(db_session, diagram) == pristine


def test_the_cache_holds_immutable_snapshots(db_session, diagram):
    _device(db_session, "snapshot-1")
    build_graph_cached(db_session, diagram)
    with diagram_graph._graph_cache_lock:
        values = list(diagram_graph._graph_cache.values())
    assert values and all(isinstance(value, bytes) for value in values)


def test_the_cache_is_bounded(db_session, diagram):
    device = _device(db_session, "bound-1")
    for index in range(diagram_graph.GRAPH_CACHE_MAX_ENTRIES * 3):
        build_graph_cached(db_session, diagram, node_positions={device.id: {"x": index, "y": 0}})
    assert diagram_graph.graph_cache_size() <= diagram_graph.GRAPH_CACHE_MAX_ENTRIES


def test_get_diagram_twice_reads_the_registry_once(client, db_session, sql_log):
    _device(db_session, "api-1")
    created = client.post(API, json={"name": "API-кэш", "group_by": "building", "collapse_threshold": 50}).json()

    first = client.get(f"{API}/{created['id']}").json()
    start = len(sql_log)
    second = client.get(f"{API}/{created['id']}").json()

    assert second == first
    assert _table_reads(sql_log, start, "physical_devices") == 0


def test_a_write_through_the_api_shows_up_in_the_next_get(client, db_session):
    created = client.post(API, json={"name": "API-сброс", "group_by": "building", "collapse_threshold": 50}).json()
    before = client.get(f"{API}/{created['id']}").json()
    server_type = db_session.query(DeviceType).filter_by(name="Сервер").one()

    assert (
        client.post("/api/v1/resources/devices", json={"device_type_id": server_type.id, "serial_number": "SN-API-NEW"}).status_code == 201
    )

    assert len(client.get(f"{API}/{created['id']}").json()["nodes"]) == len(before["nodes"]) + 1


# --- Сжатие --------------------------------------------------------------------------------------------------------------


def test_a_large_json_get_is_compressed_when_the_client_accepts_gzip(client):
    response = client.get("/api/v1/resources", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert isinstance(response.json(), list)  # клиент распаковал тело, содержимое прежнее


def test_nothing_is_compressed_for_a_client_that_does_not_ask(client):
    response = client.get("/api/v1/resources", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in response.headers


def test_a_small_response_is_left_alone(client):
    response = client.get("/api/v1/health", headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in response.headers


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/api/v1/devices", True),
        ("/api/v1/resources/interfaces", True),
        ("/api/v1/diagrams/abc", True),
        ("/api/v1/auth/users", False),  # данные учётных записей — не сжимаем (BREACH): рядом с ответом нет места для чужого ввода
        ("/api/v1/auth/me", False),
        ("/api/v1/diagrams/abc/export", False),  # файл экспорта и так сжат или отдаётся вложением
        ("/api/v1/reports/download/report.xlsx", False),
        ("/api/v1/reports/audit-log/download/a.xlsx", False),
        ("/assets/index.js", False),
        ("/", False),
    ],
)
def test_only_api_json_reads_are_candidates_for_compression(path, expected):
    assert is_compressible_path(path) is expected
