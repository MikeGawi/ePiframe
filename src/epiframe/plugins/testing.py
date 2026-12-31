"""Testing ePiframe plugins with pytest (ePiframe 2.4+).

The tests of a plugin run in the ePiframe environment (``uv run --project
<ePiframe> pytest`` in the plugin folder). Its ``tests/conftest.py``::

    pytest_plugins = ["epiframe.plugins.testing"]

and its ``pyproject.toml``::

    [tool.pytest.ini_options]
    epiframe_plugin = "calendar_ePiframe"  # the name of its folder on the frame

The root of the repository (pytest's ``rootdir``) is imported as that package,
as from the plugins folder of ePiframe (the checkout folder may have another
name, e.g. ``calendar_ePiframe.github``), so the relative imports of the plugin
work: ``from calendar_ePiframe._plugin import Plugin``.

Fixtures:

- ``global_config``: ePiframe's configuration with its defaults, in a file of
  the test (``global_config.set("language", "pl")``);
- ``plugin_folder``: a copy of the plugin (without its tests and the files of
  the repository) with ``config.cfg`` = its ``default/config.default``,
  ``is_enabled=1``;
- ``make_plugin(**entries)``: the plugin of ``plugin_folder`` with ``entries``
  set (as text, not saved);
- ``make_photo(display="epaper", vertical=False)``: a :class:`PhotoFile` of a
  sample photo converted for ``display`` (:data:`DISPLAYS`);
- ``make_tile(size, ...)``: a :class:`Tile` to draw on;
- the problems the plugin reports go to a file of the test (autouse).

:func:`check_plugin` runs the checks every plugin should pass: the metadata,
``requires``, its configuration with the defaults and every tile size (of every
kind of tile) drawn in every theme. A plugin made from the template has a test
calling it.
"""

import importlib
import importlib.machinery
import importlib.util
import logging
import shutil
import sys
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.photos.info import PhotoInfo
from epiframe.photos.model import Photo
from epiframe.plugins.base import ENABLED, PhotoFile, Plugin, PluginContext
from epiframe.plugins.manager import PLUGIN_MODULE, needs_newer
from epiframe.processing.imagemagick import ImageMagick
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import Edge, Tile, TileKind, TileSize, defaults
from epiframe.tiles.theme import Theme, ThemeName

INI_NAME = "epiframe_plugin"
CELL = 160  # pixels of a tile cell on an 800 x 480 display
# not copied with the plugin: the repository, its tests and tools
LEFT_OUT = (
    ".git",
    ".github",
    ".venv",
    "tests",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".coverage",
    "coverage.xml",
    "junit.xml",
    "badges",
)
PHOTO_FILE = "photo.bmp"
SAMPLE_TIME = datetime(2026, 6, 21, 12, 0)  # when the sample photo was taken
NEWEST = "999.0"  # a version newer than every one


@dataclass(frozen=True)
class Display:
    """A display a converted photo is made for: its size and image mode."""

    width: int
    height: int
    mode: str  # "1": black and white e-Paper, "L": grays, "RGB": HDMI


DISPLAYS = {
    "epaper": Display(800, 480, "1"),
    "gray": Display(800, 480, "L"),
    "hdmi": Display(1024, 600, "RGB"),
}

MakePlugin = Callable[..., Plugin]
MakePhoto = Callable[..., PhotoFile]
MakeTile = Callable[..., Tile]


# --------------------------------------------------------------- the package


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addini(INI_NAME, "the name of the plugin folder on the frame (package)")


def pytest_configure(config: pytest.Config) -> None:
    name = str(config.getini(INI_NAME) or "")
    if name:
        bind_package(name, config.rootpath)


def bind_package(name: str, root: Path) -> None:
    """Import the folder ``root`` as the package ``name``."""
    if name in sys.modules:
        return
    spec = importlib.machinery.ModuleSpec(name, None, is_package=True)
    spec.submodule_search_locations = [str(root)]
    sys.modules[name] = importlib.util.module_from_spec(spec)


def plugin_class(request: pytest.FixtureRequest) -> type[Plugin]:
    """The ``Plugin`` class of the package of ``epiframe_plugin``."""
    name = str(request.config.getini(INI_NAME) or "")
    if not name:
        raise pytest.UsageError(f"Set {INI_NAME} in [tool.pytest.ini_options]")
    module = importlib.import_module(f"{name}.{PLUGIN_MODULE}")
    found: type[Plugin] = module.Plugin
    return found


# ------------------------------------------------------------------ fixtures


@pytest.fixture(autouse=True)
def plugin_problems_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``report_problem()`` writes here, not in ePiframe's data folder."""
    path = tmp_path / "plugin_problems.json"
    monkeypatch.setattr(paths, "PLUGIN_PROBLEMS_FILE", str(path))
    return path


@pytest.fixture
def global_config(tmp_path: Path) -> ConfigManager:
    """ePiframe's configuration with the defaults (:func:`default_config`)."""
    return default_config(tmp_path)


def default_config(folder: Path) -> ConfigManager:
    """ePiframe's configuration with the defaults in ``folder``; its folders (the
    photos, the cache) there too, not in the folder the tests run in."""
    file = folder / "epiframe.cfg"
    file.write_text(
        f"[Sources]\nlocal_path={folder / 'photos'}\n\n"
        f"[General]\ncache_path={folder / 'cache'}\n",
        encoding="utf-8",
    )
    return ConfigManager(file, paths.CONFIG_FILE_DEFAULT)


@pytest.fixture
def plugin_folder(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """A copy of the plugin, enabled, with the default configuration."""
    root = request.config.rootpath
    name = str(request.config.getini(INI_NAME) or root.name)
    folder = tmp_path / "plugins" / name
    shutil.copytree(root, folder, ignore=shutil.ignore_patterns(*LEFT_OUT))
    default = (folder / "default" / "config.default").read_text()
    (folder / "config.cfg").write_text(enabled(default))
    return folder


def enabled(text: str) -> str:
    """The configuration ``text`` with ``is_enabled=1``."""
    lines = [
        f"{ENABLED}=1" if line.replace(" ", "").startswith(f"{ENABLED}=") else line
        for line in text.splitlines()
    ]
    return "\n".join(lines) + "\n"


@pytest.fixture
def make_plugin(
    request: pytest.FixtureRequest, plugin_folder: Path, global_config: ConfigManager
) -> MakePlugin:
    """``make_plugin(**entries)``: the plugin with the entries of its config."""

    def make(**entries: str) -> Plugin:
        logger = logging.getLogger(f"epiframe.plugins.{plugin_folder.name}")
        context = PluginContext(plugin_folder, logger, global_config)
        plugin = plugin_class(request)(context)
        for name, value in entries.items():
            plugin.config.set(name, value)
        return plugin

    return make


def sample_photo(display: Display) -> Image.Image:
    """A photo-like picture (gradients, shapes) in the mode of ``display``."""
    width, height = display.width, display.height
    image = Image.linear_gradient("L").resize((width, height)).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.ellipse((width // 8, height // 6, width // 2, height * 5 // 6), "#d04030")
    draw.rectangle(
        (width * 5 // 8, height // 4, width * 7 // 8, height * 3 // 4), "teal"
    )
    return image.convert(display.mode)


@pytest.fixture
def make_photo(tmp_path: Path, global_config: ConfigManager) -> MakePhoto:
    """``make_photo(display="epaper", vertical=False, margins=SafeMargins(),
    info=None, area=None)``: the converted photo a processing hook edits
    (``photo.path``); ``info``: its photo info (2.7); ``area``: the size of the
    photo in the converted picture (2.7, ``None``: the display); its ``config``
    is ``global_config``."""

    def make(
        display: str = "epaper",
        vertical: bool = False,
        margins: SafeMargins | None = None,
        info: PhotoInfo | None = None,
        area: tuple[int, int] | None = None,
    ) -> PhotoFile:
        shape = DISPLAYS[display]
        path = tmp_path / display / PHOTO_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        sample_photo(shape).save(path)
        return PhotoFile(
            path,
            Photo("sample.jpg", "Local", SAMPLE_TIME),
            shape.width,
            shape.height,
            horizontal=not vertical,
            rotation=90,
            image_magick=ImageMagick(global_config.get("convert_bin_path")),
            margins=margins or SafeMargins(),
            info=info,
            area=area or _upright_size(shape, vertical),
            config=global_config,
        )

    return make


def _upright_size(shape: Display, vertical: bool) -> tuple[int, int]:
    return (shape.height, shape.width) if vertical else (shape.width, shape.height)


# the cells of a strip at each edge (a grid of 5 x 3 cells)
STRIP_CELLS = {
    Edge.LEFT: (1, 3),
    Edge.RIGHT: (1, 3),
    Edge.TOP: (5, 1),
    Edge.BOTTOM: (5, 1),
}
# the shapes of the CELLS tiles every plugin should draw
CELL_SHAPES = ((1, 1), (3, 2), (1, 3), (4, 1), (5, 3))


def _span(size: TileSize, edge: Edge, cells: tuple[int, int]) -> tuple[int, int]:
    if size is TileSize.STRIP:
        return STRIP_CELLS[edge]
    return cells if size is TileSize.CELLS else size.cells


@pytest.fixture
def make_tile(global_config: ConfigManager) -> MakeTile:
    """``make_tile(size, edge=Edge.RIGHT, theme=ThemeName.LIGHT, language="en",
    cells=(3, 2), kind="", settings=None)``: a tile on the sample photo (a strip
    on the background color); ``cells``: the columns and rows of a ``CELLS``
    tile; ``kind`` and ``settings``: of a plugin with tile kinds (2.7)."""

    def make(  # noqa: PLR0913 - the fields of a tile
        size: TileSize,
        edge: Edge = Edge.RIGHT,
        theme: ThemeName = ThemeName.LIGHT,
        language: str = "en",
        cells: tuple[int, int] = (3, 2),
        *,
        kind: str = "",
        settings: Mapping[str, str] | None = None,
    ) -> Tile:
        chosen = Theme.from_config(global_config, theme)
        return tile_of(
            size, edge, chosen, language, cells, kind=kind, settings=settings
        )

    return make


def tile_of(  # noqa: PLR0913 - the fields of a tile
    size: TileSize,
    edge: Edge,
    theme: Theme,
    language: str,
    cells: tuple[int, int],
    *,
    kind: str = "",
    settings: Mapping[str, str] | None = None,
) -> Tile:
    """The tile of :func:`make_tile`."""
    strip = size is TileSize.STRIP
    span = _span(size, edge, cells)
    pixels = (span[0] * CELL, span[1] * CELL)
    image = sample_photo(Display(*pixels, "RGB"))
    if strip:
        image = Image.new("RGB", pixels, "white")
    edge_of = edge if strip else None
    return Tile(
        image,
        size,
        edge_of,
        None,
        theme,
        language,
        cells=span,
        kind=kind,
        settings=dict(settings or {}),
    )


# -------------------------------------------------------------------- checks


def check_plugin(plugin: Plugin, make_tile: MakeTile | None = None) -> None:
    """The checks every plugin should pass (``AssertionError`` says which):
    the metadata, ``requires``, the configuration valid (warnings allowed) and,
    with ``make_tile``, every tile size drawn in every theme."""
    assert plugin.name, "name is empty"
    problem = needs_newer(plugin.requires, NEWEST)
    assert not problem, problem
    plugin.config.check()  # raises the first invalid entry
    if make_tile is not None and plugin.implements("draw_tile"):
        check_tiles(plugin, make_tile)


def check_tiles(plugin: Plugin, make_tile: MakeTile) -> None:
    """Every size of tile (of every kind, with the default settings) drawn in
    every theme keeps its size."""
    for tile in _tiles(_offered(plugin), make_tile):
        before = tile.image.size
        plugin.draw_tile(tile)
        what = f"the {tile.kind} {tile.size}" if tile.kind else f"the {tile.size}"
        assert tile.image.size == before, f"{what} tile changed its size"


@dataclass(frozen=True)
class _Offered:
    """What a plugin draws: the sizes of a kind of tile ("": ``tile_sizes``) and
    the default settings of its tiles."""

    kind: str
    sizes: list[TileSize]
    settings: dict[str, str]


def _offered(plugin: Plugin) -> list[_Offered]:
    if not plugin.implements("tile_kinds"):
        sizes = [TileSize(size) for size in plugin.tile_sizes()]
        assert sizes, "draw_tile without tile_sizes"
        return [_Offered("", sizes, {})]
    kinds = _kinds(plugin)
    return [_Offered(one.key, list(one.sizes), defaults(one.options)) for one in kinds]


def _kinds(plugin: Plugin) -> list[TileKind]:
    kinds = list(plugin.tile_kinds())
    assert kinds, "draw_tile without tile_kinds"
    assert all(isinstance(kind, TileKind) for kind in kinds), "not a TileKind"
    keys = [kind.key for kind in kinds]
    assert len(set(keys)) == len(keys), "two tile kinds have the same key"
    return kinds


def _tiles(offered: list[_Offered], make_tile: MakeTile) -> Iterator[Tile]:
    for one in offered:
        for size in one.sizes:
            for theme in ThemeName:
                for tile in _shapes(size, theme, make_tile):
                    tile.kind, tile.settings = one.kind, dict(one.settings)
                    yield tile


def _shapes(size: TileSize, theme: ThemeName, make_tile: MakeTile) -> Iterator[Tile]:
    """The tiles of ``size`` to check: a strip at two edges, cells of several
    shapes."""
    if size is TileSize.STRIP:
        yield from (make_tile(size, edge, theme) for edge in (Edge.RIGHT, Edge.BOTTOM))
    elif size is TileSize.CELLS:
        yield from (make_tile(size, theme=theme, cells=one) for one in CELL_SHAPES)
    else:
        yield make_tile(size, theme=theme)
