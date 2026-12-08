"""The documentation's relative links and anchors lead somewhere."""

import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^```.*?^```", re.S | re.M)


def _documents() -> list[Path]:
    files = [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "promo" / "README.md"]
    files += sorted((ROOT / "docs").rglob("*.md")) + sorted((ROOT / "deploy").rglob("*.md"))
    return [path for path in files if path.exists()]


def _slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation dropped, spaces to hyphens."""
    heading = re.sub(r"`|\*\*|\[|\]\([^)]*\)", "", heading.strip().lower())
    kept = "".join(
        character
        for character in heading
        if character in " -_" or unicodedata.category(character)[0] in "LN"
    )
    return kept.replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    text = FENCE.sub("", path.read_text(encoding="utf-8"))
    anchors: set[str] = set()
    for heading in re.findall(r"^#{1,6} (.+)$", text, re.M):
        slug = _slug(heading)
        number = 0
        while (slug if not number else f"{slug}-{number}") in anchors:
            number += 1
        anchors.add(slug if not number else f"{slug}-{number}")
    return anchors


def test_documentation_links_and_anchors_resolve():
    problems = []
    for path in _documents():
        text = FENCE.sub("", path.read_text(encoding="utf-8"))
        for target in LINK.findall(text):
            if re.match(r"[a-z]+:", target) or target.startswith("<"):
                continue  # external link, mailto:
            file_part, _, anchor = target.partition("#")
            destination = (path.parent / file_part).resolve() if file_part else path
            name = f"{path.relative_to(ROOT)} → {target}"
            if not destination.exists():
                problems.append(f"{name}: missing file")
            elif anchor and destination.suffix == ".md" and anchor not in _anchors(destination):
                problems.append(f"{name}: no heading « {anchor} »")
    assert problems == []


def test_every_document_is_listed_in_the_index():
    index = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    for path in sorted((ROOT / "docs").glob("*.md")):
        if path.name != "README.md":
            assert f"({path.name})" in index, path.name
    assert "(specs/README.md)" in index
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "(docs/README.md)" in readme and "(docs/user-guide.md)" in readme


def test_slug_follows_github():
    assert _slug("Windows (PowerShell)") == "windows-powershell"
    assert _slug("Upkeep: tasks, agenda, contracts, diagnostics, claims") == (
        "upkeep-tasks-agenda-contracts-diagnostics-claims"
    )
    assert _slug("### `GET /api/v1/properties`".lstrip("# ")) == "get-apiv1properties"
