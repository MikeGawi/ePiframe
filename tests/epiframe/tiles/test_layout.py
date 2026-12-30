import logging
from pathlib import Path

import pytest

from epiframe.tiles.layout import read_layout, write_layout
from epiframe.tiles.model import Edge, Placement, TileSize
from epiframe.tiles.theme import ThemeName

PLACEMENTS = [
    Placement("calendar", TileSize.STRIP, edge=Edge.RIGHT),
    Placement("epiframe.weather", TileSize.SMALL, column=0, row=2),
]


def test_write_and_read(tmp_path: Path) -> None:
    path = tmp_path / "plugins" / "tiles.cfg"  # no plugins folder yet

    write_layout(path, PLACEMENTS)

    assert path.read_text() == (
        "[calendar]\nsize = strip\nedge = right\n\n"
        "[epiframe.weather]\nsize = small\ncolumn = 0\nrow = 2\n"
    )
    assert read_layout(path) == PLACEMENTS


def test_no_file(tmp_path: Path) -> None:
    assert read_layout(tmp_path / "tiles.cfg") == []


def test_wrong_entries_are_skipped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "tiles.cfg"
    path.write_text(
        "[clock]\nsize = huge\n\n[moon]\nsize = small\ncolumn = x\n\n"
        "[air]\nsize = small\ncolumn = 1\n"
    )

    with caplog.at_level(logging.ERROR):
        assert read_layout(path) == [Placement("air", TileSize.SMALL, column=1)]

    assert "Tile of clock skipped" in caplog.text
    assert "Tile of moon skipped" in caplog.text


@pytest.mark.parametrize("content", ["no section", None])
def test_unreadable_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: str | None
) -> None:
    path = tmp_path / "tiles.cfg"
    if content is None:
        path.mkdir()  # not a file
    else:
        path.write_text(content)

    assert read_layout(path) == []
    assert "Can't read the tiles layout" in caplog.text


def test_placement_text() -> None:
    assert PLACEMENTS[0].text() == "strip at the right"
    assert PLACEMENTS[1].text() == "small at column 1, row 3"
    cells = Placement("calendar", TileSize.CELLS, 1, 0, columns=3, rows=2)
    assert cells.text() == "3 x 2 cells at column 2, row 1"


def test_cells_tile(tmp_path: Path) -> None:
    path = tmp_path / "tiles.cfg"
    placement = Placement("calendar", TileSize.CELLS, 1, 0, columns=3, rows=2)

    write_layout(path, [placement])

    assert path.read_text() == (
        "[calendar]\nsize = cells\ncolumn = 1\nrow = 0\ncolumns = 3\nrows = 2\n"
    )
    assert read_layout(path) == [placement]
    assert placement.span == (3, 2)
    assert Placement("clock", TileSize.WIDE, columns=3).span == (2, 1)


def test_cells_tile_without_cells(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "tiles.cfg"
    path.write_text("[calendar]\nsize = cells\ncolumns = 0\n")

    assert read_layout(path) == []
    assert "at least one column and one row" in caplog.text


def test_a_tile_with_its_own_theme(tmp_path: Path) -> None:
    path = tmp_path / "tiles.cfg"
    placement = Placement("clock", TileSize.SMALL, theme=ThemeName.DARK)

    write_layout(path, [placement])

    assert "theme = dark" in path.read_text()
    assert read_layout(path) == [placement]


def test_tiles_of_kinds_with_settings(tmp_path: Path) -> None:
    path = tmp_path / "tiles.cfg"
    template = "{weekday}\n  {date} # day\\n"
    placements = [
        Placement("info/text", TileSize.WIDE, settings=(("template", template),)),
        Placement("weather/days", TileSize.STRIP, edge=Edge.BOTTOM),
        Placement("info/text", TileSize.SMALL, 4, settings=(("template", "x"),)),
    ]

    write_layout(path, placements)

    assert path.read_text() == (
        "[info/text]\nsize = wide\ncolumn = 0\nrow = 0\n"
        "option.template = {weekday}\\n  {date} # day\\\\n\n\n"
        "[weather/days]\nsize = strip\nedge = bottom\n\n"
        "[info/text 2]\nsource = info/text\nsize = small\ncolumn = 4\nrow = 0\n"
        "option.template = x\n"
    )
    assert read_layout(path) == placements


def test_a_layout_of_2_6_is_read(tmp_path: Path) -> None:
    path = tmp_path / "tiles.cfg"
    path.write_text("[clock]\nsize = small\ncolumn = 1\n")

    assert read_layout(path) == [Placement("clock", TileSize.SMALL, 1)]
