"""B-7 код-ревью: проверка параметров сервиса резервных копий PostgreSQL в docker-compose.yml.

Значение с ведущим нулём (`08`, `00`) раньше проходило проверку «целое больше нуля», а затем `$((BACKUP_KEEP + 1))` читал его как
восьмеричное (`08` → «Illegal number», ротация не выполнялась, дампы копились) или давало `tail -n +1` (`00` → ротация удаляла все
копии, включая свежую). Docker в тестовой среде недоступен: блок проверок из `command` выполняется обычной оболочкой `sh` (в образе
`postgres:16-alpine` это BusyBox ash —
на нём поведение не проверено, но разбор `case` и арифметика у ash/dash совпадают).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))


def _validation_block() -> str:
    """Начало `command` сервиса копий — до `trap`: `set -eu`, umask и проверки параметров; `$$` compose превращает в `$`."""
    (service,) = [s for s in COMPOSE["services"].values() if "BACKUP_KEEP" in (s.get("environment") or {})]
    script = service["command"][0].replace("$$", "$")
    return script.split("trap ", 1)[0]


def _run(keep: str, interval: str = "86400") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", "-c", _validation_block()],
        env={"PATH": "/usr/bin:/bin", "BACKUP_KEEP": keep, "BACKUP_INTERVAL_SECONDS": interval},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.skipif(shutil.which("sh") is None, reason="нужна оболочка sh")
class TestBackupParameters:
    @pytest.mark.parametrize("value", ["", "abc", "0", "00", "08", "09", "-1", "1.5", " 7"])
    def test_a_bad_keep_value_is_refused_with_exit_code_64(self, value):
        result = _run(keep=value)
        assert result.returncode == 64, f"BACKUP_KEEP={value!r}: {result.stderr}"
        assert "BACKUP_KEEP" in result.stderr

    @pytest.mark.parametrize("value", ["", "abc", "0", "00", "08", "-1"])
    def test_a_bad_interval_value_is_refused_with_exit_code_64(self, value):
        result = _run(keep="7", interval=value)
        assert result.returncode == 64, f"BACKUP_INTERVAL_SECONDS={value!r}: {result.stderr}"
        assert "BACKUP_INTERVAL_SECONDS" in result.stderr

    @pytest.mark.parametrize("value", ["7", "14", "365"])
    def test_a_good_keep_value_passes(self, value):
        assert _run(keep=value).returncode == 0

    @pytest.mark.parametrize("value", ["60", "86400"])
    def test_a_good_interval_value_passes(self, value):
        assert _run(keep="7", interval=value).returncode == 0


def test_documentation_says_without_leading_zeros():
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in ("BACKUP_INTERVAL_SECONDS", "BACKUP_KEEP"):
        line = next(line for line in env_example.splitlines() if f"# {name}=" in line or line.startswith(f"{name}="))
        context = env_example[env_example.index(line) - 400 : env_example.index(line) + 200]
        assert "без ведущих нулей" in context, f".env.example: у {name} нет пояснения про ведущие нули"
        assert f"| `{name}` |" in readme
    assert readme.count("без ведущих нулей") >= 2


def test_documentation_says_the_dumps_belong_to_root():
    """Вариант (а) по решению владельца: поведение не меняется, но неожиданность при восстановлении описана (в Docker не проверялось)."""
    assert "root:root" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "принадлежат root" in (ROOT / ".env.example").read_text(encoding="utf-8")
