"""Структура CHANGELOG.md и архивов docs/changelog/: новые записи сверху, старые версии — в архивах по линиям версий.

Файл вырос до 1,2 МБ и дописывался в конец: свежее приходилось искать внизу, а GitHub не показывает такие файлы целиком. Теперь
в CHANGELOG.md блоки «Не выпущено» и последние версии (от новых к старым), версии до 2.159.0 — в docs/changelog/2.A-2.B.md.
"""

from __future__ import annotations

import re
from pathlib import Path

from app import config as app_config

ROOT = Path(__file__).resolve().parents[2]
CHANGELOG = ROOT / "CHANGELOG.md"
ARCHIVE_DIR = ROOT / "docs" / "changelog"
ARCHIVE_NAME = re.compile(r"2\.(?P<low>\d+)-2\.(?P<high>\d+)\.md")
RELEASE = re.compile(r"(?P<major>\d+)\.(?P<minor>\d+)(?:\.(?P<patch>\d+))?")


def _headings(path: Path, prefix: str = "### ") -> list[str]:
    return [line[len(prefix) :].strip() for line in path.read_text(encoding="utf-8").splitlines() if line.startswith(prefix)]


def _release_minor(heading: str) -> int | None:
    """Второе число версии в заголовке записи; None — блок «Не выпущено» (в его заголовке бывают даты вида 02.12.2026)."""
    if heading.startswith("Не выпущено"):
        return None
    match = RELEASE.match(heading)
    assert match, f"заголовок записи без номера версии и не «Не выпущено»: {heading!r}"
    return int(match["minor"])


def _github_anchor(heading: str) -> str:
    """Якорь заголовка, как его строит GitHub: строчные буквы, без знаков препинания, пробелы → дефисы."""
    return re.sub(r"[^\w\- ]", "", heading.lower().replace("`", "")).replace(" ", "-")


def _archives() -> list[Path]:
    return sorted(ARCHIVE_DIR.glob("*.md"))


def test_unreleased_blocks_come_first_and_only_in_the_main_file():
    kinds = [_release_minor(heading) is None for heading in _headings(CHANGELOG)]
    assert kinds == sorted(kinds, reverse=True), "блоки «Не выпущено» должны идти сверху, до первой выпущенной версии"
    for archive in _archives():
        assert all(_release_minor(heading) is not None for heading in _headings(archive)), (
            f"{archive.name}: в архиве нет блоков «Не выпущено»"
        )


def test_the_newest_released_version_in_the_main_file_is_the_application_version():
    released = [heading for heading in _headings(CHANGELOG) if _release_minor(heading) is not None]
    assert RELEASE.match(released[0]).group(0) == app_config.APP_VERSION, "верхняя выпущенная запись — текущая версия приложения"


def test_archives_hold_exactly_the_versions_their_names_promise_and_older_than_the_main_file():
    archives = _archives()
    assert archives, "архивов нет"
    main_minors = [minor for heading in _headings(CHANGELOG) if (minor := _release_minor(heading)) is not None]
    highest_archived = 0
    for archive in archives:
        name = ARCHIVE_NAME.fullmatch(archive.name)
        assert name, f"{archive.name}: имя архива — 2.A-2.B.md по диапазону версий"
        minors = [_release_minor(heading) for heading in _headings(archive)]
        assert all(int(name["low"]) <= minor <= int(name["high"]) for minor in minors), f"{archive.name}: версия вне диапазона из имени"
        highest_archived = max(highest_archived, *minors)
    assert min(main_minors) > highest_archived, "в основном файле только версии новее архивных"


def test_every_release_heading_exists_once_across_all_files():
    headings = [heading for path in (CHANGELOG, *_archives()) for heading in _headings(path)]
    assert len(headings) == len(set(headings))


def test_links_inside_the_changelog_files_resolve():
    """Ссылки вида (#якорь) ведут на заголовок того же файла; прежние два указателя на разделы README в архиве такими не были."""
    for path in (CHANGELOG, *_archives()):
        text = path.read_text(encoding="utf-8")
        anchors = {_github_anchor(heading) for level in ("# ", "## ", "### ", "#### ", "##### ") for heading in _headings(path, level)}
        for anchor in re.findall(r"\]\(#([^)]+)\)", text):
            assert anchor in anchors, f"{path.name}: ссылка #{anchor} не ведёт ни на один заголовок файла"
        for target, anchor in re.findall(r"\]\((\.\./\.\./README\.md)#([^)]+)\)", text):
            readme_headings = [h for level in ("## ", "### ", "#### ") for h in _headings(ROOT / "README.md", level)]
            assert anchor in {_github_anchor(heading) for heading in readme_headings}, (
                f"{path.name}: {target}#{anchor} — нет такого раздела"
            )


def test_readme_links_to_the_changelog_files_and_their_sections_resolve():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\(\./((?:CHANGELOG\.md|docs/changelog/[^)#]*))(?:#([^)]+))?\)", text)
    assert links, "README ссылается на CHANGELOG и архивы"
    for target, anchor in links:
        path = ROOT / target
        assert path.exists(), f"README: нет {target}"
        if anchor:
            anchors = {_github_anchor(heading) for level in ("### ", "#### ") for heading in _headings(path, level)}
            assert anchor in anchors, f"README: в {target} нет раздела #{anchor}"
