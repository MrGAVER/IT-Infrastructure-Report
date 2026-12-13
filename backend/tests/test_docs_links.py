"""Целостность документации: README — короткая входная точка, подробности лежат в docs/ (ревью 2.164.0, рекомендация 6).

Разбиение README на страницы ломается тихо: переносимый раздел оставляет в других файлах ссылки на старые якоря, а новая страница
остаётся без пути из оглавления. Тест проверяет все относительные ссылки Markdown (файл существует, якорь есть в заголовках цели),
что каждая страница docs/ доступна из docs/README.md и README.md, что у страницы один заголовок первого уровня и что README
не разрастается обратно в справочник.

Запуск: pytest backend/tests/test_docs_links.py -v
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
README_MAX_LINES = 120  # входная точка: описание, быстрый старт, оглавление документации, версия; подробности — в docs/
LINK = re.compile(r"\]\(([^)\s]+)\)")
TEMPLATED = re.compile(r"[{}<>*]")


def _github_anchor(heading: str) -> str:
    return re.sub(r"[^\w\- ]", "", heading.lower().replace("`", "")).replace(" ", "-")


def _markdown_files() -> list[Path]:
    files = [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "frontend-vue" / "README.md", ROOT / "installer" / "README_EXE.md"]
    files += sorted(DOCS.rglob("*.md"))
    return [path for path in files if path.exists()]


def _headings(path: Path) -> list[tuple[int, str]]:
    """Заголовки файла вне блоков кода: (уровень, текст)."""
    found, fence = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            fence = not fence
        match = None if fence else re.match(r"^(#{1,6}) (.+?)\s*$", line)
        if match:
            found.append((len(match.group(1)), match.group(2)))
    return found


def _anchors(path: Path) -> set[str]:
    """Якоря заголовков так, как их строит GitHub, с суффиксами -1, -2 у повторов."""
    seen: dict[str, int] = {}
    anchors = set()
    for _, text in _headings(path):
        base = _github_anchor(text)
        count = seen.get(base, 0)
        seen[base] = count + 1
        anchors.add(base if count == 0 else f"{base}-{count}")
    return anchors


def _links(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"```.*?```", "", text, flags=re.S)  # внутри блоков кода скобки — не ссылки
    text = re.sub(r"`[^`\n]*`", "", text)
    return LINK.findall(text)


def _problems(path: Path) -> list[str]:
    problems = []
    for link in _links(path):
        if re.match(r"^[a-z]+:", link) or link.startswith("//") or TEMPLATED.search(link):
            continue
        target, _, fragment = link.partition("#")
        resolved = path if not target else (path.parent / target).resolve()
        label = f"{path.relative_to(ROOT).as_posix()}: ]({link})"
        if not resolved.exists():
            problems.append(f"{label} — нет такого файла")
        elif fragment and resolved.is_file() and resolved.suffix == ".md" and fragment not in _anchors(resolved):
            problems.append(f"{label} — в {resolved.relative_to(ROOT).as_posix()} нет заголовка с таким якорем")
    return problems


@pytest.mark.parametrize("path", _markdown_files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_relative_links_and_anchors_resolve(path):
    assert _problems(path) == []


def _pages() -> list[Path]:
    return sorted(path for path in DOCS.glob("*.md") if path.name != "README.md")


def test_the_walk_finds_the_documentation_pages():
    assert len(_pages()) >= 10


@pytest.mark.parametrize("page", _pages(), ids=lambda p: p.name)
def test_every_page_is_reachable_from_the_indexes(page):
    for index in (DOCS / "README.md", ROOT / "README.md"):
        targets = {(index.parent / link.partition("#")[0]).resolve() for link in _links(index) if not link.startswith(("http", "#"))}
        assert page.resolve() in targets, f"{page.name} не упомянута в {index.relative_to(ROOT).as_posix()}"


@pytest.mark.parametrize("page", _pages(), ids=lambda p: p.name)
def test_a_page_has_one_top_level_heading_and_starts_with_it(page):
    first = page.read_text(encoding="utf-8").splitlines()[0]
    top_level = [text for level, text in _headings(page) if level == 1]
    assert first.startswith("# ") and len(top_level) == 1, f"{page.name}: нужен ровно один заголовок «# …» в первой строке"


def test_readme_stays_an_entry_point():
    lines = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= README_MAX_LINES, f"README разросся до {len(lines)} строк: подробности — в docs/"


def test_the_problem_detector_catches_a_broken_link(tmp_path, monkeypatch):
    broken = tmp_path / "page.md"
    broken.write_text("# Страница\n\n[нет файла](./missing.md) и [нет якоря](#nothing)\n", encoding="utf-8")
    monkeypatch.setattr(Path, "relative_to", lambda self, other: Path(self.name))  # файл вне репозитория: имя без пути
    problems = _problems(broken)
    assert len(problems) == 2


# История версий живёт в CHANGELOG.md и архивах docs/changelog/; страницы описывают, как приложение работает сейчас.
# Заметки к обновлению («перед обновлением до 2.159.0», «с 2.161.0 добавлены миграции») под правило не подпадают: это инструкции.
HISTORY_IN_PAGES = re.compile(
    r"\(с \d\.\d+\.\d+[;)]|\bкак раньше\b|\bкак и раньше\b|(?:см\. )?(?:в )?запис[иь] \d\.\d+\.\d+|\(см\. \d\.\d+\.\d+\)"
)


@pytest.mark.parametrize("page", _pages(), ids=lambda p: p.name)
def test_pages_do_not_narrate_the_version_history(page):
    offenders = [
        f"{page.name}:{n}" for n, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1) if HISTORY_IN_PAGES.search(line)
    ]
    assert offenders == [], "история версий — в CHANGELOG.md и docs/changelog/, на странице опишите текущее поведение"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Дашборд «Стеки устройств» (с 2.160.0): карточки", True),
        ("блокировка действует для всех адресов, как раньше.", True),
        ("Подробности — в записи 2.39.0 истории", True),
        ("Перед обновлением рабочей базы до 2.159.0 остановите приложение.", False),
        ("С 2.161.0 добавлены ещё три миграции.", False),
    ],
)
def test_the_history_pattern(text, expected):
    assert bool(HISTORY_IN_PAGES.search(text)) is expected
