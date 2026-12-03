"""A-19: формирование Excel-отчёта не должно замедляться линейно-квадратично из-за оформления листов.

Раньше 80% времени `build_report` занимал `excel_layout.apply_sheet_layout`: на каждую ячейку создавался и хешировался новый `Border`,
а `ws.max_column`/`ws.max_row` (обход всех ячеек листа) вычислялись на каждую строку и каждую группу. Теперь границы берутся из кэша,
размеры листа считаются один раз. Внешний вид файла при этом не изменился (стили и листы побайтно те же — проверено при выполнении
тикета на эталонной базе).

Пороги заданы с большим запасом относительно измеренного (80 устройств ≈ 0.25 с, 200 — ≈ 0.5 с на обычной машине): тест ловит возврат
к квадратичному поведению, а не шум CI-раннера.

Абсолютные пороги зависят от машины и нагрузки: под `pytest -n 4` на одном ядре порог 3 с даёт ложный красный (3,56 с). Поэтому
на медленном или занятом окружении пороги масштабируются множителем `INFRA_REGISTRY_PERF_FACTOR` (например, 2 — вдвое мягче;
по умолчанию 1). Нормальный путь — запускать эти тесты отдельно и не параллельно: `pytest -m slow -p no:xdist`, как делает CI.
"""

from __future__ import annotations

import cProfile
import math
import os
import pstats
import time
import zipfile
from pathlib import Path

import pytest
from report_bench_seed import seed_large_registry

from app import reporting

PORTS_PER_DEVICE = 8
PERF_FACTOR_ENV = "INFRA_REGISTRY_PERF_FACTOR"


def _budget(seconds: float, env: dict[str, str] | None = None) -> float:
    """Порог времени в секундах с учётом множителя INFRA_REGISTRY_PERF_FACTOR (пусто или не задан — 1).

    Множитель должен быть конечным числом больше нуля: иначе тест молча проходил бы при любом времени или никогда."""
    raw = (os.environ if env is None else env).get(PERF_FACTOR_ENV, "").strip()
    if not raw:
        return seconds
    try:
        factor = float(raw)
    except ValueError:
        raise ValueError(f"{PERF_FACTOR_ENV}: ожидается число, получено {raw!r}") from None
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError(f"{PERF_FACTOR_ENV}: множитель должен быть конечным числом больше 0, получено {raw!r}")
    return seconds * factor


def _build(session, directory: Path) -> Path:
    return reporting.build_report(session, directory)


@pytest.mark.slow
def test_report_for_200_devices_is_built_within_the_limit(db_session, tmp_path):
    seed_large_registry(db_session, devices=200, ports_per_device=PORTS_PER_DEVICE, connections=100)
    started = time.perf_counter()
    path = _build(db_session, tmp_path)
    elapsed = time.perf_counter() - started
    assert path.is_file()
    limit = _budget(4.0)
    assert elapsed <= limit, f"200 устройств × {PORTS_PER_DEVICE} портов: {elapsed:.2f} с (лимит {limit:g} с)"


@pytest.mark.slow
def test_layout_is_a_minor_share_of_report_time(db_session, tmp_path):
    seed_large_registry(db_session, devices=80, ports_per_device=PORTS_PER_DEVICE, connections=40)
    profiler = cProfile.Profile()
    profiler.enable()
    _build(db_session, tmp_path)
    profiler.disable()
    stats = pstats.Stats(profiler)
    layout = sum(
        cumulative for (_file, _line, name), (_cc, _nc, _tt, cumulative, _callers) in stats.stats.items() if name == "apply_sheet_layout"
    )
    share = layout / stats.total_tt
    assert 0 < share < 0.4, f"оформление листов занимает {share:.0%} времени отчёта (было ~85%, ожидается < 40%)"


@pytest.mark.slow
def test_best_of_two_report_runs_stays_within_the_limit(db_session, tmp_path):
    seed_large_registry(db_session, devices=200, ports_per_device=PORTS_PER_DEVICE, connections=100)
    timings = {}
    for _attempt in range(2):  # лучший из двух: первый прогон прогревает кэши и импорты
        started = time.perf_counter()
        _build(db_session, tmp_path)
        elapsed = time.perf_counter() - started
        timings["full"] = min(timings.get("full", elapsed), elapsed)
    limit = _budget(3.0)
    assert timings["full"] <= limit, f"лучший из двух прогонов: {timings['full']:.2f} с (лимит {limit:g} с)"


def test_border_table_stays_small_and_has_no_duplicates(db_session, tmp_path):
    """Кэш границ не плодит записей: в styles.xml столько границ, сколько различных сочетаний сторон (сетка, рамка и её углы)."""
    seed_large_registry(db_session, devices=30, ports_per_device=PORTS_PER_DEVICE, connections=15)
    path = _build(db_session, tmp_path)
    with zipfile.ZipFile(path) as archive:
        styles = archive.read("xl/styles.xml").decode("utf-8")
    borders = styles.split("<borders", 1)[1].split("</borders>", 1)[0]
    entries = borders.split("<border>")[1:] + borders.split("<border ")[1:]
    assert 2 <= len(entries) <= 40
    assert len(entries) == len(set(entries)), "в таблице границ есть одинаковые записи"


class TestPerfFactor:
    def test_default_factor_is_one(self):
        assert _budget(3.0, {}) == 3.0
        assert _budget(3.0, {PERF_FACTOR_ENV: "  "}) == 3.0

    def test_factor_scales_the_limit(self):
        assert _budget(3.0, {PERF_FACTOR_ENV: "2"}) == 6.0
        assert _budget(4.0, {PERF_FACTOR_ENV: "0.5"}) == 2.0

    @pytest.mark.parametrize("value", ["0", "-1", "abc", "nan", "inf"])
    def test_invalid_factor_is_an_error_naming_the_variable(self, value):
        with pytest.raises(ValueError, match=PERF_FACTOR_ENV):
            _budget(3.0, {PERF_FACTOR_ENV: value})
