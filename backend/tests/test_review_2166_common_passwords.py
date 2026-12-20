"""Код-ревью 2.166.1, п. 7: политика паролей отклоняет самые распространённые пароли.

`Password1` проходил прежние правила (длина, буква и цифра). Словарь содержит только те частые пароли, которые правила длины и состава
пропускают: остальные из десяти тысяч самых частых и так отсекаются ими.
Запуск: pytest backend/tests/test_review_2166_common_passwords.py -v
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.constants import ErrorCode
from app.services.auth.common_passwords import COMMON_PASSWORDS
from app.services.auth.passwords import validate_password_strength


@pytest.mark.parametrize("password", ["Password1", "password1", "QWERTY123", "iloveyou1"])
def test_a_common_password_is_rejected_in_any_letter_case(password):
    with pytest.raises(HTTPException) as caught:
        validate_password_strength(password)
    assert caught.value.status_code == 422
    assert caught.value.detail["code"] == ErrorCode.WEAK_PASSWORD
    assert "распространённый" in caught.value.detail["message"]


@pytest.mark.parametrize("password", ["Admin1234", "Viewer1234", "Correct-Horse-9!", "Xk9-vT2m-Qa7w"])
def test_an_uncommon_password_is_accepted(password):
    validate_password_strength(password, username="someone")


def test_the_dictionary_is_normalised_for_the_casefolded_lookup():
    assert len(COMMON_PASSWORDS) > 200
    assert all(word == word.casefold() and word.strip() == word and word for word in COMMON_PASSWORDS)


def test_the_dictionary_holds_only_what_the_other_rules_let_through():
    # Запись, которую отсёк бы минимум длины или требование «буква и цифра», не нужна: она раздувала бы модуль без пользы.
    assert all(len(word) >= 8 and any(c.isalpha() for c in word) and any(c.isdigit() for c in word) for word in COMMON_PASSWORDS)


def test_the_length_rule_is_still_reported_first():
    with pytest.raises(HTTPException) as caught:
        validate_password_strength("pass1")
    assert "не короче" in caught.value.detail["message"]
