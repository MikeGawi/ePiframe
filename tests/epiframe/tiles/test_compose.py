import logging
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image, ImageDraw

from epiframe.photos.model import Photo
from epiframe.plugins.problems import ProblemStore
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.compose import FrameTiles, TileSource, plugin_sources
from epiframe.tiles.layout import write_layout
from epiframe.tiles.model import AreaKind, Edge, PhotoArea, Placement, Tile, TileSize
from epiframe.tiles.paint import Painter
from epiframe.tiles.theme import ThemeName

PHOTO = Photo("a.jpg", "Local", datetime(2026, 1, 1))


class Config:
    """800x480, horizontal unless said otherwise, automatic cells."""

    def __init__(self, **values: str) -> None:
        self.values = {
            "image_width": "800",
            "image_height": "480",
            "horizontal": "1",
            "turned": "0",
            "rotation": "90",
            "tile_cell": "",
            "safe_margin_left": "0",
            "safe_margin_top": "0",
            "safe_margin_right": "0",
            "safe_margin_bottom": "0",
            "display_type": "SPI",
            "epaper_color": "BW",
            "tile_theme": "light",
            "photo_area": "whole",
            "language": "en",
            "message_strip_rows": "1",
        } | values

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


def black(tile: Tile) -> None:
    ImageDraw.Draw(tile.image).rectangle((0, 0, tile.width, tile.height), "black")


SEEN: list[Tile] = []


def record(tile: Tile) -> None:
    SEEN.append(tile)
    black(tile)


def tiles(
    tmp_path: Path, placements: list[Placement], config: Config | None = None
) -> FrameTiles:
    write_layout(tmp_path / "tiles.cfg", placements)
    sources = [
        TileSource("clock", "Clock", [TileSize.SMALL], record),
        TileSource("calendar", "Calendar", [TileSize.STRIP, TileSize.CELLS], record),
    ]
    return FrameTiles(config or Config(), sources, tmp_path)


@pytest.mark.parametrize(
    ("placement", "cells", "size"),
    [
        (
            Placement("calendar", TileSize.CELLS, 1, 0, columns=3, rows=2),
            (3, 2),
            (480, 320),
        ),
        (Placement("calendar", TileSize.STRIP, edge=Edge.BOTTOM), (5, 1), (800, 160)),
        (Placement("clock", TileSize.SMALL, 4, 2), (1, 1), (160, 160)),
    ],
)
def test_the_tile_knows_its_cells(
    tmp_path: Path, placement: Placement, cells: tuple[int, int], size: tuple[int, int]
) -> None:
    SEEN.clear()
    image = Image.new("RGB", (800, 480), "white")

    tiles(tmp_path, [placement]).draw_on(image, PHOTO)

    assert [(tile.cells, tile.image.size) for tile in SEEN] == [(cells, size)]


@pytest.mark.parametrize("mode", ["1", "L", "RGB", "P"])
def test_draws_in_the_mode_of_the_file(tmp_path: Path, mode: str) -> None:
    path = tmp_path / "photo.bmp"
    white = Image.new("RGB", (800, 480), "white")
    white.putpixel((799, 0), (0, 0, 0))  # the palette of the display: both colors
    stored = white.convert("P", palette=Image.Palette.ADAPTIVE, colors=2)
    (stored if mode == "P" else white.convert(mode)).save(path)
    SEEN.clear()

    tiles(tmp_path, [Placement("clock", TileSize.SMALL, column=1, row=2)]).draw(
        path, PHOTO
    )

    with Image.open(path) as result:
        assert result.mode == mode
        rgb = result.convert("RGB")
        assert rgb.getpixel((200, 400)) == (0, 0, 0)
        assert rgb.getpixel((100, 400)) == (255, 255, 255)
    assert SEEN[0].size is TileSize.SMALL
    assert (SEEN[0].edge, SEEN[0].photo) == (None, PHOTO)
    assert (SEEN[0].width, SEEN[0].height) == (160, 160)


def with_picture(tile: Tile) -> None:
    ImageDraw.Draw(tile.image).rectangle((0, 0, tile.width, tile.height), "gray")
    Painter(tile).picture(Image.new("RGB", (10, 10), "gray"), (0, 0, 80, 80))
    tile.pictures.append((150, 150, 400, 400))  # out of the tile: cut to it


@pytest.mark.parametrize("mode", ["1", "P"])
def test_only_the_pictures_are_dithered(tmp_path: Path, mode: str) -> None:
    path = tmp_path / "photo.bmp"
    white = Image.new("RGB", (800, 480), "white")
    white.putpixel((799, 0), (0, 0, 0))
    stored = white.convert("P", palette=Image.Palette.ADAPTIVE, colors=2)
    (stored if mode == "P" else white.convert(mode)).save(path)
    sources = [TileSource("cover", "Cover", [TileSize.SMALL], with_picture)]
    write_layout(tmp_path / "tiles.cfg", [Placement("cover", TileSize.SMALL)])

    FrameTiles(Config(), sources, tmp_path).draw(path, PHOTO)

    with Image.open(path) as result:
        rgb = result.convert("RGB")
    picture = {color for _, color in rgb.crop((0, 0, 80, 80)).getcolors() or []}
    assert picture == {(0, 0, 0), (255, 255, 255)}  # gray: dots of both
    flat = {color for _, color in rgb.crop((90, 0, 150, 80)).getcolors() or []}
    assert len(flat) == 1  # the rest of the tile: one color, sharp
    corner = {color for _, color in rgb.crop((150, 150, 160, 160)).getcolors() or []}
    assert len(corner) == 2
    assert rgb.getpixel((170, 170)) == (255, 255, 255)  # outside: the photo


def test_vertical_frame(tmp_path: Path) -> None:
    path = tmp_path / "photo.bmp"
    Image.new("RGB", (800, 480), "white").save(path)  # stored turned
    config = Config(horizontal="0", rotation="90")

    tiles(
        tmp_path, [Placement("calendar", TileSize.STRIP, edge=Edge.TOP)], config
    ).draw(path, None)

    with Image.open(path) as result:
        assert result.size == (800, 480)
        upright = result.transpose(Image.Transpose.ROTATE_90)
        assert upright.size == (480, 800)
        assert upright.getpixel((240, 50)) == (0, 0, 0)  # the top strip
        assert upright.getpixel((240, 700)) == (255, 255, 255)


def test_nothing_placed_leaves_the_file(tmp_path: Path) -> None:
    path = tmp_path / "photo.bmp"
    path.write_bytes(b"not even an image")

    tiles(tmp_path, []).draw(path, None)

    assert path.read_bytes() == b"not even an image"


def broken(tile: Tile) -> None:
    raise ValueError("broken")


def resized(tile: Tile) -> None:
    tile.image = tile.image.resize((10, 10))


@pytest.mark.parametrize(
    ("draw", "message"),
    [(broken, "failed: ValueError('broken')"), (resized, "it is (10, 10)")],
)
def test_a_wrong_tile_is_left_out(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, draw: object, message: str
) -> None:
    path = tmp_path / "photo.bmp"
    Image.new("RGB", (800, 480), "white").save(path)
    write_layout(tmp_path / "tiles.cfg", [Placement("clock", TileSize.SMALL)])
    source = TileSource("clock", "Clock", [TileSize.SMALL], draw)  # type: ignore[arg-type]

    FrameTiles(Config(), [source], tmp_path).draw(path, None)

    assert message in caplog.text
    with Image.open(path) as result:
        assert result.convert("RGB").getpixel((10, 10)) == (255, 255, 255)


def test_problems_are_logged_and_left_out(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "photo.bmp"
    Image.new("RGB", (800, 480), "white").save(path)
    frame_tiles = tiles(
        tmp_path,
        [
            Placement("calendar", TileSize.STRIP, edge=Edge.RIGHT),
            Placement("clock", TileSize.SMALL, column=4),
        ],
    )

    with caplog.at_level(logging.WARNING):
        frame_tiles.draw(path, None)

    assert "Tile left out: Clock overlaps Calendar" in caplog.messages
    assert frame_tiles.reserved() == SafeMargins(0, 0, 160, 0)


class FakePlugin:
    def __init__(self, folder: str, sizes: Iterable[str] | Exception) -> None:
        self.name = folder.title()
        self.folder = folder
        self.sizes = sizes

    def tile_sizes(self) -> Iterable[str]:
        if isinstance(self.sizes, Exception):
            raise self.sizes
        return self.sizes

    def draw_tile(self, tile: Tile) -> None: ...


def test_plugin_sources(caplog: pytest.LogCaptureFixture) -> None:
    plugins = [
        FakePlugin("clock", ["small", "wide"]),
        FakePlugin("none", []),
        FakePlugin("odd", ["huge"]),
        FakePlugin("bug", OSError("x")),
    ]

    sources = plugin_sources(plugins)  # type: ignore[arg-type]

    assert [(source.key, source.sizes) for source in sources] == [
        ("clock", [TileSize.SMALL, TileSize.WIDE])
    ]
    assert sources[0].name == "Clock"
    assert "Plugin Odd has wrong tile sizes" in caplog.text
    assert "Plugin Bug has wrong tile sizes: OSError('x')" in caplog.text


def test_tile_size_cells() -> None:
    assert [size.cells for size in TileSize] == [(1, 1), (2, 1), (2, 2), (1, 1), (1, 1)]
    assert TileSize.values() == ["small", "wide", "large", "strip", "cells"]
    assert Edge.values() == ["left", "top", "right", "bottom"]


def test_tiles_get_the_theme_and_the_language(tmp_path: Path) -> None:
    SEEN.clear()
    config = Config(tile_theme="dark", language="pl", epaper_color="BW+Red")
    placements = [Placement("clock", TileSize.SMALL, theme=ThemeName.CLEAR)]

    tiles(tmp_path, placements, config).draw_on(Image.new("RGB", (800, 480)), PHOTO)
    tiles(tmp_path, [Placement("clock", TileSize.SMALL)], config).draw_on(
        Image.new("RGB", (800, 480)), PHOTO
    )

    own, common = SEEN
    assert (own.theme.name, own.theme.accent, own.language) == (
        ThemeName.CLEAR,
        (255, 0, 0),
        "pl",
    )
    assert common.theme.name is ThemeName.DARK


class BrokenTile(FakePlugin):
    def __init__(self) -> None:
        super().__init__("bug", ["small"])
        self.error: Exception | None = OSError("no font")

    def draw_tile(self, tile: Tile) -> None:
        if self.error:
            raise self.error


def test_failed_tile_is_a_problem_of_the_plugin() -> None:
    plugin = BrokenTile()
    (source,) = plugin_sources([plugin])  # type: ignore[list-item]
    tile = MagicMock(spec=Tile)

    with pytest.raises(OSError, match="no font"):
        source.draw(tile)
    assert ProblemStore().problems()["bug"].problem == (
        "The tile failed: OSError('no font')"
    )
    plugin.error = None
    source.draw(tile)
    assert ProblemStore().problems() == {}


def test_photo_area(tmp_path: Path) -> None:
    strip = Placement("calendar", TileSize.STRIP, edge=Edge.LEFT)

    frame = tiles(tmp_path, [strip], Config(photo_area="right"))

    assert frame.area == PhotoArea(AreaKind.RIGHT)
    assert frame.reserved() == SafeMargins(left=320)  # the strip lies beside it
    assert frame.problems == []


def test_photo_area_outside_the_grid(tmp_path: Path) -> None:
    area = PhotoArea(AreaKind.CELLS, 4, 0, 2, 1)
    sources = [TileSource("clock", "Clock", [TileSize.SMALL], black)]

    frame = FrameTiles(Config(), sources, tmp_path, [], area)

    assert frame.problems == [
        "photo area: outside the grid of 5 x 3 cells (the whole display)"
    ]
    assert frame.reserved() == SafeMargins()
