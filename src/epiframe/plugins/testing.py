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
``requires``, its configuration with the defaults and every tile size drawn in
every theme. A plugin made from the template has a test calling it.
"""

import importlib
import importlib.machinery
import importlib.util
import logging
import shutil
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.photos.model import Photo
from epiframe.plugins.base import ENABLED, PhotoFile, Plugin, PluginContext
from epiframe.plugins.manager import PLUGIN_MODULE, needs_newer
from epiframe.processing.imagemagick import ImageMagick
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import Edge, Tile, TileSize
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
    """``make_photo(display="epaper", vertical=False, margins=SafeMargins())``:
    the converted photo a processing hook edits (``photo.path``)."""

    def make(
        display: str = "epaper",
        vertical: bool = False,
        margins: SafeMargins | None = None,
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
        )

    return make


TILE_PIXELS = {
    TileSize.SMALL: (CELL, CELL),
    TileSize.WIDE: (2 * CELL, CELL),
    TileSize.LARGE: (2 * CELL, 2 * CELL),
}
STRIP_PIXELS = {
    Edge.LEFT: (CELL, 3 * CELL),
    Edge.RIGHT: (CELL, 3 * CELL),
    Edge.TOP: (5 * CELL, CELL),
    Edge.BOTTOM: (5 * CELL, CELL),
}


@pytest.fixture
def make_tile(global_config: ConfigManager) -> MakeTile:
    """``make_tile(size, edge=Edge.RIGHT, theme=ThemeName.LIGHT, language="en")``:
    a tile on the sample photo (a strip on the background color)."""

    def make(
        size: TileSize,
        edge: Edge = Edge.RIGHT,
        theme: ThemeName = ThemeName.LIGHT,
        language: str = "en",
    ) -> Tile:
        strip = size is TileSize.STRIP
        pixels = STRIP_PIXELS[edge] if strip else TILE_PIXELS[size]
        image = sample_photo(Display(*pixels, "RGB"))
        if strip:
            image = Image.new("RGB", pixels, "white")
        chosen = Theme.from_config(global_config, theme)
        return Tile(image, size, edge if strip else None, None, chosen, language)

    return make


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
    sizes = [TileSize(size) for size in plugin.tile_sizes()]
    assert sizes, "draw_tile without tile_sizes"
    for tile in _tiles(sizes, make_tile):
        before = tile.image.size
        plugin.draw_tile(tile)
        assert tile.image.size == before, f"the {tile.size} tile changed its size"


def _tiles(sizes: list[TileSize], make_tile: MakeTile) -> Iterator[Tile]:
    edges = (Edge.RIGHT, Edge.BOTTOM)
    for size in sizes:
        for theme in ThemeName:
            if size is TileSize.STRIP:
                yield from (make_tile(size, edge, theme) for edge in edges)
            else:
                yield make_tile(size, theme=theme)
