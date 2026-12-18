import subprocess
import sys
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from scripts import docs_site

BLOB = docs_site.BLOB


@pytest.mark.parametrize(
    ("target", "source", "expected"),
    [
        ("#usage", "INSTALL.md", "#usage"),
        ("https://example.com/a.md", "README.md", "https://example.com/a.md"),
        ("mailto:someone@example.com", "README.md", "mailto:someone@example.com"),
        ("INSTALL.md", "README.md", "install.md"),
        (
            "INSTALL.md#google-drive-source",
            "README.md",
            "install.md#google-drive-source",
        ),
        ("../INSTALL.md#diagnostics", "docs/API.md", "install.md#diagnostics"),
        ("API.md", "docs/MIGRATION.md", "api.md"),
        ("docs/RELEASE_CHECKLIST.md", "CONTRIBUTING.md", "release-checklist.md"),
        ("docs/assets/logo.png", "README.md", "assets/logo.png"),
        (
            "assets/overview-light.svg",
            "docs/ARCHITECTURE.md",
            "assets/overview-light.svg",
        ),
        ("install.sh", "INSTALL.md", BLOB + "install.sh"),
        (
            "src/epiframe/config/config.default",
            "INSTALL.md",
            BLOB + "src/epiframe/config/config.default",
        ),
        ("../src/epiframe/cli.py#L10", "docs/API.md", BLOB + "src/epiframe/cli.py#L10"),
    ],
)
def test_site_link(target: str, source: str, expected: str) -> None:
    assert docs_site.site_link(target, source) == expected


def test_rewrite_links() -> None:
    text = (
        "See [the docs](INSTALL.md#api) and [GitHub](https://github.com).\n"
        '<img src="docs/assets/logo.png" width="10">\n'
        '<source srcset="docs/assets/web-dark.webp">\n'
        '<a href="CONTRIBUTING.md">contributing</a>\n'
    )

    assert docs_site.rewrite_links(text, "README.md") == (
        "See [the docs](install.md#api) and [GitHub](https://github.com).\n"
        '<img src="assets/logo.png" width="10">\n'
        '<source srcset="assets/web-dark.webp">\n'
        '<a href="contributing.md">contributing</a>\n'
    )


def lines(*rows: str) -> str:
    return "".join(row + "\n" for row in rows)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            lines("* a", "  * b", "    more of b", "  * c", "* d"),
            lines("* a", "    * b", "      more of b", "    * c", "* d"),
            id="nested by two",
        ),
        pytest.param(
            lines("1. a", "   * b", "     * c", "2. d"),
            lines("1. a", "    * b", "        * c", "2. d"),
            id="ordered, nested by three, three levels",
        ),
        pytest.param(
            lines("* a", "    * b", "* c"),
            lines("* a", "    * b", "* c"),
            id="already four",
        ),
        pytest.param(
            lines("* a", "  continued", "lazy continuation", "* b"),
            lines("* a", "  continued", "lazy continuation", "* b"),
            id="continuation lines",
        ),
        pytest.param(
            lines("The script:", "* does this", "* and that"),
            lines("The script:", "", "* does this", "* and that"),
            id="list right after a paragraph",
        ),
        pytest.param(
            lines("* a", "  * b", "", "Text.", "  * c"),
            lines("* a", "    * b", "", "Text.", "", "  * c"),
            id="a paragraph ends the lists",
        ),
        pytest.param(
            lines("* a", "  * b", "# Heading", "  * c"),
            lines("* a", "    * b", "# Heading", "", "  * c"),
            id="a heading ends the lists",
        ),
        pytest.param(
            lines("* a", "  * b", "", "  ```", "  * not an item", "  ```", "  after"),
            lines("* a", "    * b", "", "  ```", "  * not an item", "  ```", "  after"),
            id="fenced block of the outer item",
        ),
        pytest.param(
            lines("* a", "  * b", "    ```", "    code", "    ```"),
            lines("* a", "    * b", "      ```", "      code", "      ```"),
            id="fenced block of a nested item",
        ),
        pytest.param(
            lines("```", "  * code", "```", "", "    indented code"),
            lines("```", "  * code", "```", "", "    indented code"),
            id="no lists",
        ),
    ],
)
def test_indent_lists(text: str, expected: str) -> None:
    assert docs_site.indent_lists(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('<div align="center">\n', '<div align="center" markdown>\n'),
        ("<div>\n", "<div markdown>\n"),
        ('<div markdown="1">\n', '<div markdown="1">\n'),  # kept
        ("<details>\n", "<details markdown>\n"),
        ("<divider>\n", "<divider>\n"),
        ("text <div>\n", "text <div>\n"),  # inline: not a block
    ],
)
def test_markdown_in_html(text: str, expected: str) -> None:
    assert docs_site.markdown_in_html(text) == expected


def test_page_text_drops_the_table_of_contents() -> None:
    text = lines(
        "# Title",
        "## Table of Contents",
        "<!--ts-->",
        "   * [Usage](#usage)",
        "      * [More](#more)",
        "<!--te-->",
        "## Usage",
        "See [API](docs/API.md).",
    )

    assert docs_site.page_text(text, "INSTALL.md") == lines(
        "# Title", "## Usage", "See [API](api.md)."
    )


def repository(root: Path) -> Path:
    for source in docs_site.PAGES:
        (root / source).parent.mkdir(parents=True, exist_ok=True)
        (root / source).write_text(f"# {source}\ntext\n")
    (root / "README.md").write_text("# Home\n![logo](docs/assets/logo.png)\n")
    (root / "docs/assets/sub").mkdir(parents=True)
    (root / "docs/assets/logo.png").write_bytes(b"png")
    (root / "docs/assets/sub/picture.svg").write_text("<svg/>")
    return root


def test_stage(tmp_path: Path) -> None:
    root = repository(tmp_path / "repository")
    staging = root / "build/docs"
    staging.mkdir(parents=True)
    (staging / "old.md").write_text("an old page")

    pages = docs_site.stage(root, staging)

    assert pages == list(docs_site.PAGES.values())
    assert sorted(path.name for path in staging.glob("*.md")) == sorted(pages)
    assert (staging / "index.md").read_text() == "# Home\n![logo](assets/logo.png)\n"
    assert (staging / "assets/logo.png").read_bytes() == b"png"
    assert (staging / "assets/sub/picture.svg").read_text() == "<svg/>"


def test_the_pages_exist() -> None:
    for source in docs_site.PAGES:
        assert (docs_site.REPOSITORY / source).is_file(), source


@pytest.mark.parametrize(
    ("arguments", "command"),
    [
        ([], ["build", "--clean", "--strict"]),
        (["--serve"], ["serve"]),
    ],
)
def test_main_runs_zensical(
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
    command: list[str],
) -> None:
    root = repository(tmp_path)
    mocker.patch.object(docs_site, "REPOSITORY", root)
    run = mocker.patch.object(
        subprocess, "run", return_value=subprocess.CompletedProcess([], 3)
    )

    assert docs_site.main(arguments) == 3

    run.assert_called_once_with(
        [sys.executable, "-m", "zensical", *command, "--config-file", "zensical.toml"],
        cwd=root,
        check=False,
    )
    assert (root / "build/docs/index.md").is_file()
    assert capsys.readouterr().out == f"{len(docs_site.PAGES)} pages in build/docs\n"


def test_main_stage_only(tmp_path: Path, mocker: MockerFixture) -> None:
    root = repository(tmp_path)
    mocker.patch.object(docs_site, "REPOSITORY", root)
    run = mocker.patch.object(subprocess, "run")

    assert docs_site.main(["--stage-only"]) == 0

    run.assert_not_called()
    assert (root / "build/docs/install.md").is_file()
