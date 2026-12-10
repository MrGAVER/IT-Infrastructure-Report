"""Имена упавших тестов попадают в аннотации проверки GitHub Actions (tests/ci_annotations.py).

Сквозные тесты запускают настоящий pytest в подпроцессе: только так видно главное свойство команды `::error` — она стоит в начале
строки (иначе runner её не распознаёт), не дублируется при pytest-xdist и молчит вне Actions.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from ci_annotations import github_error_annotation, pytest_terminal_summary

TESTS_DIR = Path(__file__).resolve().parent

FAILING_TESTS = """
def test_passes():
    assert True


def test_fails_with_multiline_message():
    assert "a,b:c" == "x", "причина, с запятой: и 100% двоеточием\\nвторая строка"


def test_fails_too():
    assert 1 == 2
"""


def _run_pytest(tmp_path: Path, *extra_args: str, in_actions: bool) -> list[str]:
    (tmp_path / "test_sample.py").write_text(FAILING_TESTS, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ACTIONS", "GITHUB_WORKSPACE")}
    env["PYTHONPATH"] = str(TESTS_DIR)
    if in_actions:
        env["GITHUB_ACTIONS"] = "true"
        env["GITHUB_WORKSPACE"] = str(tmp_path)
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "ci_annotations", f"--rootdir={tmp_path}", *extra_args]
    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    assert result.returncode == 1, result.stdout + result.stderr  # два упавших теста
    return result.stdout.splitlines()


def test_failed_tests_are_reported_as_error_annotations_at_the_start_of_a_line(tmp_path):
    annotations = [line for line in _run_pytest(tmp_path, in_actions=True) if "::error" in line]

    assert len(annotations) == 2
    assert all(line.startswith("::error title=") for line in annotations), "runner распознаёт команду только в начале строки"
    assert any("test_sample.py::test_fails_too" in line for line in annotations)
    assert all(",file=test_sample.py,line=" in line for line in annotations), "аннотация привязана к строке теста"


def test_annotations_are_not_duplicated_under_xdist(tmp_path):
    annotations = [line for line in _run_pytest(tmp_path, "-n", "2", in_actions=True) if "::error" in line]

    assert len(annotations) == 2


def test_nothing_is_printed_outside_github_actions(tmp_path):
    assert not [line for line in _run_pytest(tmp_path, in_actions=False) if "::error" in line]


def test_message_is_escaped_for_workflow_commands():
    report = SimpleNamespace(
        nodeid="tests/test_x.py::test_y[a\nb]",
        when="call",
        fspath=None,
        location=None,
        longreprtext="def test_y():\nE   AssertionError: 100% не равно,\nE   вторая: строка",
    )

    annotation = github_error_annotation(report)

    assert "\n" not in annotation and "\r" not in annotation
    assert annotation.startswith("::error title=")
    assert "100%25 не равно," in annotation, "% экранируется, запятая в сообщении — нет"
    assert "test_y[a%0Ab]" in annotation, "перевод строки в идентификаторе теста экранируется"


def test_setup_errors_and_long_messages_are_marked_and_truncated():
    report = SimpleNamespace(nodeid="t.py::test_z", when="setup", fspath=None, location=None, longreprtext="E   " + "x" * 5000)

    annotation = github_error_annotation(report)

    assert "title=Тест%3A ошибка подготовки (setup)" in annotation
    assert len(annotation) < 1000


def test_conftest_wires_the_hook_into_the_project_test_run(request):
    """Остальные тесты подключают плагин сами (`-p`); этот проверяет, что в обычном прогоне проекта хук включён через conftest.py."""
    implementations = request.config.hook.pytest_terminal_summary.get_hookimpls()

    assert any(implementation.function is pytest_terminal_summary for implementation in implementations)
