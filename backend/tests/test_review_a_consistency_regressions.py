"""Регрессионные тесты замечаний кода-ревью ветки integration/single-instance-lock-and-ui-fixes-2026-11-28 к проверке данных (A-*).

Исходно воспроизводящие (красные на коде ветки); после исправлений — постоянные тесты.
"""

from __future__ import annotations

from datetime import datetime

from test_consistency_approvals import APPROVALS, _duplicate_finding, _duplicate_ip


def test_a5_approval_time_carries_the_utc_offset(client, db_session):
    """Время одобрения — ISO 8601 со смещением, как во всех остальных ответах API: скрипт не должен прочитать его как местное время."""
    _duplicate_ip(db_session)
    fingerprint = _duplicate_finding(client)["fingerprint"]
    created = client.post(APPROVALS, json={"fingerprint": fingerprint}).json()

    for approved_at in (created["approval"]["approved_at"], _duplicate_finding(client)["approval"]["approved_at"]):
        assert approved_at.endswith("+00:00"), f"время одобрения без смещения часового пояса: {approved_at}"
        assert datetime.fromisoformat(approved_at).utcoffset().total_seconds() == 0
