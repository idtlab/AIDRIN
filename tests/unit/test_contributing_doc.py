"""Contract checks for links and heading anchors in root CONTRIBUTING.md."""

import re
from pathlib import Path
from urllib.parse import unquote


REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRIBUTING = REPO_ROOT / "CONTRIBUTING.md"


def _github_anchor(heading_text: str) -> str:
    """Compute GitHub's Markdown heading anchor slug."""
    slug = heading_text.strip().lower()
    slug = re.sub(r"[`*_~]", "", slug)
    slug = re.sub(r"[^a-z0-9\s-]", "", slug)
    slug = re.sub(r"\s", "-", slug)
    return slug


def test_contributing_internal_anchors_and_relative_links_resolve():
    text = CONTRIBUTING.read_text(encoding="utf-8")
    assert text.strip(), "CONTRIBUTING.md must not be empty"

    in_fence = False
    headings = []
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            match = re.match(r"^#{1,6}\s+(.+)$", line)
            if match:
                headings.append(_github_anchor(match.group(1)))

    anchors = set(headings)
    assert len(headings) == len(anchors), "Duplicate heading anchors in CONTRIBUTING.md"

    outside_fences = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    outside_code = re.sub(r"`[^`]+`", "", outside_fences)

    for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", outside_code):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        if target.startswith("#"):
            assert target[1:] in anchors, f"Broken internal anchor: {target}"
            continue
        path_part = unquote(target.split("#", 1)[0])
        resolved = (REPO_ROOT / path_part).resolve()
        assert resolved.exists(), f"Broken relative link in CONTRIBUTING.md: {target}"
