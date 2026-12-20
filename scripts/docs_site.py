#!/usr/bin/env python3
"""Build the ePiframe docs site (GitHub Pages) from the Markdown docs.

The Markdown files stay where GitHub shows them (``README.md``, ``INSTALL.md``,
``CONTRIBUTING.md``, ``docs/*.md``) and stay the only source. This script copies
them into :data:`STAGING` in the layout of the site (:data:`PAGES`), adapts what
GitHub and Zensical (Python-Markdown) read differently, and runs
``zensical build`` with ``zensical.toml`` (the site goes to ``build/site``):

- links between the docs point to the pages of the site, links to images to the
  site's ``assets/`` and links to other files of the repository to GitHub;
- nested lists indented by 2 or 3 spaces get 4 per level (Python-Markdown nests
  only by 4);
- the hand-made tables of contents (``<!--ts-->`` … ``<!--te-->``, with their
  heading) are dropped: every page of the site shows its own;
- HTML blocks (``<div>``, ``<details>``) get the ``markdown`` attribute: GitHub
  reads the Markdown inside them (e.g. the earlier releases of the README),
  Python-Markdown only with it (``md_in_html``).

The docs workflow runs it for every pull request and publishes the site from
master::

    uv run --only-group docs python scripts/docs_site.py           # build
    uv run --only-group docs python scripts/docs_site.py --serve   # preview
"""

import argparse
import posixpath
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
STAGING = Path("build/docs")  # zensical.toml: docs_dir (relative to the repository)
CONFIG = "zensical.toml"
BLOB = "https://github.com/MikeGawi/ePiframe/blob/master/"
ASSETS = "docs/assets/"
# repository file -> page of the site (all pages are at the top of the site)
PAGES = {
    "README.md": "index.md",
    "INSTALL.md": "install.md",
    "docs/DISPLAYS.md": "displays.md",
    "docs/ARCHITECTURE.md": "architecture.md",
    "docs/API.md": "api.md",
    "docs/MIGRATION.md": "migration.md",
    "CONTRIBUTING.md": "contributing.md",
    "docs/RELEASE_CHECKLIST.md": "release-checklist.md",
}

# [text](target) and the HTML attributes of the docs: src, srcset, href
MARKDOWN_LINK = re.compile(r"(\]\()([^)\s]+)(\))")
HTML_LINK = re.compile(r'((?:src|srcset|href)=")([^"]+)(")')
SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)
FENCE = re.compile(r"^\s*(```|~~~)")
LIST_ITEM = re.compile(r"^( *)([-*+]|\d+[.)]) ")
TOC = re.compile(
    r"(?:^#+ Table of Contents\n+)?^<!--ts-->$.*?^<!--te-->\n", re.M | re.S
)
INDENT = 4  # spaces per list level for Python-Markdown
# an opening <div ...> or <details ...> tag without the markdown attribute
HTML_BLOCK = re.compile(r"^(<(?:div|details)\b(?![^>]*\bmarkdown\b)[^>]*)>", re.M)


def site_link(target: str, source: str) -> str:
    """``target`` of a link in the repository file ``source``, for the site."""
    if target.startswith("#") or SCHEME.match(target):
        return target
    path, hash_mark, anchor = target.partition("#")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
    if resolved in PAGES:
        return PAGES[resolved] + hash_mark + anchor
    if resolved.startswith(ASSETS):
        return "assets/" + resolved.removeprefix(ASSETS) + hash_mark + anchor
    return BLOB + resolved + hash_mark + anchor


def rewrite_links(text: str, source: str) -> str:
    """The Markdown and HTML links of ``text`` (from ``source``) for the site."""

    def replace(match: re.Match[str]) -> str:
        return match[1] + site_link(match[2], source) + match[3]

    return HTML_LINK.sub(replace, MARKDOWN_LINK.sub(replace, text))


@dataclass
class ListIndenter:
    """Gives nested list items :data:`INDENT` spaces per level.

    ``items`` holds the open items: (indent in the source, indent on the site).
    A continuation line keeps its place relative to its item.
    """

    items: list[tuple[int, int]] = field(default_factory=list)
    fenced: bool = False
    shift: int = 0  # of the lines of the open fenced block
    previous: str = ""  # the previous line

    def line(self, line: str) -> str:
        result = self._line(line)
        self.previous = line
        return result

    def _line(self, line: str) -> str:
        if self.fenced or FENCE.match(line):
            return self._fence_line(line)
        item = LIST_ITEM.match(line)
        if item:
            return self._gap() + self._item(line, len(item[1]))
        if self._ends_lists(line):
            self.items.clear()
        return self._continuation(line)

    def _ends_lists(self, line: str) -> bool:
        """A heading, or a paragraph after a blank line (not a lazy continuation
        line of an item)."""
        if not line.strip() or line.startswith(" "):
            return False
        return line.startswith("#") or not self.previous.strip()

    def _fence_line(self, line: str) -> str:
        if not self.fenced:
            self.shift = self._shift_for(self._indent(line))
        if FENCE.match(line):
            self.fenced = not self.fenced
        return self._shifted(line, self.shift)

    def _gap(self) -> str:
        """GitHub starts a list right after a paragraph, Python-Markdown only after
        a blank line."""
        return "\n" if self.previous.strip() and not self.items else ""

    def _item(self, line: str, indent: int) -> str:
        # close its siblings and their children
        while self.items and self.items[-1][0] >= indent:
            self.items.pop()
        new = len(self.items) * INDENT if self.items else indent
        self.items.append((indent, new))
        return " " * new + line[indent:]

    def _continuation(self, line: str) -> str:
        if not line.strip():
            return line
        return self._shifted(line, self._shift_for(self._indent(line)))

    def _shift_for(self, indent: int) -> int:
        """The shift of a line indented by ``indent``: the one of the deepest open
        item it belongs to."""
        for source, new in reversed(self.items):
            if source < indent:
                return new - source
        return 0

    @staticmethod
    def _indent(line: str) -> int:
        return len(line) - len(line.lstrip(" "))

    @staticmethod
    def _shifted(line: str, shift: int) -> str:
        return " " * shift + line if shift > 0 else line


def indent_lists(text: str) -> str:
    indenter = ListIndenter()
    return "".join(indenter.line(line) for line in text.splitlines(keepends=True))


def markdown_in_html(text: str) -> str:
    """``text`` with the Markdown inside its HTML blocks read on the site."""
    return HTML_BLOCK.sub(r"\1 markdown>", text)


def page_text(text: str, source: str) -> str:
    """The repository file ``source`` with the content ``text`` as a page."""
    return indent_lists(markdown_in_html(rewrite_links(TOC.sub("", text), source)))


def stage(repository: Path, staging: Path) -> list[str]:
    """Copy the pages and the assets into ``staging``; return the pages."""
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for source, page in PAGES.items():
        text = (repository / source).read_text(encoding="utf-8")
        (staging / page).write_text(page_text(text, source), encoding="utf-8")
    shutil.copytree(repository / ASSETS, staging / "assets")
    return list(PAGES.values())


def parse_arguments(arguments: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--serve",
        action="store_true",
        help="serve the site on http://localhost:8000 instead of building it",
    )
    parser.add_argument(
        "--stage-only",
        action="store_true",
        help=f"only copy the pages into {STAGING}",
    )
    return parser.parse_args(arguments)


def main(arguments: Sequence[str] | None = None) -> int:
    options = parse_arguments(arguments)
    pages = stage(REPOSITORY, REPOSITORY / STAGING)
    print(f"{len(pages)} pages in {STAGING}")
    if options.stage_only:
        return 0
    command = ["serve"] if options.serve else ["build", "--clean", "--strict"]
    zensical = [sys.executable, "-m", "zensical", *command, "--config-file", CONFIG]
    return subprocess.run(zensical, cwd=REPOSITORY, check=False).returncode  # noqa: S603


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
