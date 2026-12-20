"""Переключатели безопасности в настройках разбираются строго: опечатка — ошибка запуска, а не молчаливое значение по умолчанию.

`INFRA_REGISTRY_AUTH_LOCKOUT_KNOWN_CLIENT_BYPASS=disable` (или `fals`, `нет`) оставляло исключение для «знакомых адресов» ВКЛЮЧЁННЫМ: любое
значение вне `{0, false, no, off}` считалось «да». Теперь допустимы только `1/0`, `true/false`, `yes/no`, `on/off`, остальное — ошибка с
именем переменной (как у `INFRA_REGISTRY_COOKIE_SECURE`). Запуск: pytest backend/tests/test_config_strict_bool.py -v
"""

from __future__ import annotations

import pytest
from app import config
from app.config import Settings, _bool_env, _float_env, _int_env, _optional_float_env, _optional_int_env, _tristate_env

NAME = "INFRA_REGISTRY_AUTH_LOCKOUT_KNOWN_CLIENT_BYPASS"


@pytest.mark.parametrize("raw", ["1", "true", "TRUE", " yes ", "On"])
def test_true_spellings(raw):
    assert _bool_env("X", False, env={"X": raw}) is True


@pytest.mark.parametrize("raw", ["0", "false", "False", " no ", "OFF"])
def test_false_spellings(raw):
    assert _bool_env("X", True, env={"X": raw}) is False


@pytest.mark.parametrize("default", [True, False])
@pytest.mark.parametrize("env", [{}, {"X": ""}, {"X": "   "}])
def test_unset_or_empty_means_the_default(default, env):
    assert _bool_env("X", default, env=env) is default


@pytest.mark.parametrize("raw", ["disable", "fals", "нет", "2", "enabled", "y", "of"])
def test_a_typo_is_a_startup_error_naming_the_variable(raw):
    with pytest.raises(ValueError, match=r"^X: .*допустимы"):
        _bool_env("X", True, env={"X": raw})


@pytest.mark.parametrize("raw", ["disable", "fals", "нет"])
def test_the_lockout_bypass_switch_rejects_a_typo(raw):
    with pytest.raises(ValueError, match=NAME):
        Settings.from_env({NAME: raw})


@pytest.mark.parametrize(("raw", "expected"), [("", True), ("1", True), ("off", False), ("No", False)])
def test_the_lockout_bypass_switch_keeps_the_valid_values(raw, expected):
    assert Settings.from_env({NAME: raw}).auth_lockout_known_client_bypass is expected


def test_tristate_shares_the_spellings_with_the_bool_parser():
    for raw, expected in [("auto", None), ("", None), ("on", True), ("0", False)]:
        assert _tristate_env("X", env={"X": raw}) is expected
    with pytest.raises(ValueError, match="X"):
        _tristate_env("X", env={"X": "maybe"})


def test_there_is_one_set_of_true_and_false_spellings():
    assert config._TRUE == frozenset({"1", "true", "yes", "on"})
    assert config._FALSE == frozenset({"0", "false", "no", "off"})
    assert config._TRUE.isdisjoint(config._FALSE)


class TestTypedNumberHelpers:
    def test_int_and_float_values_have_their_types(self):
        assert _int_env("X", 5, env={"X": "7"}) == 7 and isinstance(_int_env("X", 5, env={"X": "7"}), int)
        assert _int_env("X", 5, env={}) == 5
        assert _float_env("X", 1.5, env={"X": "2.5"}) == 2.5 and isinstance(_float_env("X", 1, env={}), float)

    def test_bounds_and_garbage_are_startup_errors(self):
        with pytest.raises(ValueError, match="X"):
            _int_env("X", 5, minimum=1, env={"X": "0"})
        with pytest.raises(ValueError, match="X"):
            _int_env("X", 5, env={"X": "много"})
        with pytest.raises(ValueError, match="X"):
            _float_env("X", 1.0, env={"X": "nan"})

    def test_optional_variants_return_none_when_unset(self):
        assert _optional_int_env("X", env={}) is None
        assert _optional_int_env("X", env={"X": "3"}) == 3
        assert _optional_float_env("X", env={"X": " "}) is None
        assert _optional_float_env("X", env={"X": "2.5"}) == 2.5
        with pytest.raises(ValueError, match="X"):
            _optional_int_env("X", env={"X": "-1"})
