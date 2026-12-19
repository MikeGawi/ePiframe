"""Every file of ``static/`` and ``docs/assets/`` is used: a file nothing refers
to any more fails here (the WebUI and the docs would carry it for nothing).

A file counts as used when its name appears in the files that can refer to it
(templates, Python code, the CSS and JS of ``static/``, the Markdown docs and
the configuration of the docs site).
Licence texts that come with vendored files are kept without a reference.
"""

import re
from collections.abc import Iterable
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[1]
LICENCE_TEXT = re.compile(r"(LICENSE|OFL)[^/]*\.txt$")


def files(directory: Path) -> list[Path]:
    return sorted(path for path in directory.rglob("*") if path.is_file())


def text_of(paths: Iterable[Path]) -> str:
    return "\n".join(path.read_text(errors="replace") for path in paths)


def unused(assets: Iterable[Path], references: str) -> list[str]:
    """Names of ``assets`` that ``references`` doesn't mention (licence texts
    excepted)."""
    return [
        path.name
        for path in assets
        if not LICENCE_TEXT.search(path.name) and path.name not in references
    ]


def web_references() -> str:
    static = REPOSITORY / "static"
    return text_of(
        [
            *(REPOSITORY / "templates").rglob("*.html"),
            *(REPOSITORY / "src").rglob("*.py"),
            *static.rglob("*.css"),
            *static.rglob("*.js"),
        ]
    )


def doc_references() -> str:
    return text_of(
        [
            *REPOSITORY.glob("*.md"),
            *(REPOSITORY / "docs").rglob("*.md"),
            REPOSITORY / "zensical.toml",  # the docs site
        ]
    )


def test_static_files_are_used() -> None:
    assert unused(files(REPOSITORY / "static"), web_references()) == []


def test_doc_assets_are_used() -> None:
    assert unused(files(REPOSITORY / "docs" / "assets"), doc_references()) == []


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("used.png", False),
        ("unused.png", True),
        ("rapidoc-LICENSE.txt", False),  # licence texts need no reference
        ("Inter-OFL.txt", False),
        ("notes.txt", True),
    ],
)
def test_unused(tmp_path: Path, name: str, found: bool) -> None:
    asset = tmp_path / name
    asset.write_text("x")

    assert unused([asset], '<img src="used.png">') == ([name] if found else [])
