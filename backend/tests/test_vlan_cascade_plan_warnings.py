"""Границы предупреждений плана каскада, которые не достигаются сценариями через API.

Запуск: pytest backend/tests/test_vlan_cascade_plan_warnings.py -v
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.vlan_mode_cascade.model import LARGE_CASCADE_PORTS
from app.services.vlan_mode_cascade.plan_warnings import plan_warnings


def _plan(ports: int, *, empty: bool = False) -> dict:
    totals = {"ports": ports, "immediate_ports": 0, "immediate_devices": 0, "deferred_ports": 0}
    return {"empty": empty, "target_mode": "access", "groups": [], "ports": [], "totals": totals}


def _change() -> SimpleNamespace:
    return SimpleNamespace(start_id="a", changed_ports={"a": "trunk"}, group_of_port={}, inactive_ports=set())


@pytest.mark.parametrize(("ports", "codes"), [(LARGE_CASCADE_PORTS, []), (LARGE_CASCADE_PORTS + 1, ["large"])])
def test_large_scope_warning_starts_above_the_limit(ports, codes):
    assert [warning["code"] for warning in plan_warnings(_plan(ports), _change())] == codes


def test_empty_plan_has_no_warnings():
    assert plan_warnings(_plan(LARGE_CASCADE_PORTS + 1, empty=True), _change()) == []
