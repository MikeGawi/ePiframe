"""epiframe.plugins.testing: a fake plugin repository tested with pytester."""

import itertools
import sys
from pathlib import Path

import pytest

from epiframe.plugins import testing
from epiframe.plugins.testing import (
    DISPLAYS,
    Display,
    bind_package,
    enabled,
    sample_photo,
)
from epiframe.tiles.model import Edge, Tile, TileSize
from epiframe.tiles.theme import LIGHT

DEFAULT = """[General]

# Enable the plugin.
# Default: 0 (off)
is_enabled = 0

# The text.
text=Hello
"""
PLUGIN = """
from epiframe.config.property import ConfigProperty, PropertyType
from epiframe.plugins.base import Plugin as PluginBase
from epiframe.tiles.model import TileSize


class Plugin(PluginBase):
    name = "Sample"
    requires = "2.4"

    def settings(self):
        return [*super().settings(), ConfigProperty("text", dependency="is_enabled")]
"""
TILES = """
    def tile_sizes(self):
        return [TileSize.SMALL, TileSize.STRIP, TileSize.CELLS]

    def draw_tile(self, tile):
        tile.image.paste("black", (0, 0, 4, 4))
"""
CONFTEST = 'pytest_plugins = ["epiframe.plugins.testing"]\n'
NAMES = (f"sample_plugin_{number}" for number in itertools.count())


def repository(
    pytester: pytest.Pytester, plugin: str = PLUGIN, ini: bool = True
) -> str:
    """A plugin repository (``<name>.github``) in pytester's folder: the name."""
    name = next(NAMES)
    root = pytester.path
    (root / "default").mkdir()
    (root / "default" / "config.default").write_text(DEFAULT)
    (root / "config.cfg").write_text(DEFAULT)
    (root / "_plugin.py").write_text(plugin)
    (root / "assets").mkdir()
    (root / "assets" / "font.ttf").write_text("x")
    (root / ".git").mkdir()
    option = f'epiframe_plugin = "{name}"\n' if ini else ""
    (root / "pyproject.toml").write_text(f"[tool.pytest.ini_options]\n{option}")
    (root / "tests").mkdir()
    (root / "tests" / "conftest.py").write_text(CONFTEST)
    return name


def run(pytester: pytest.Pytester, test: str) -> pytest.RunResult:
    (pytester.path / "tests" / "test_plugin.py").write_text(test)
    return pytester.runpytest_inprocess("-p", "no:cacheprovider", "-q")


def test_plugin_checked(pytester: pytest.Pytester) -> None:
    name = repository(pytester, PLUGIN + TILES)
    result = run(
        pytester,
        f"""
import sys
from {name}._plugin import Plugin as Imported
from epiframe.config import paths
from epiframe.plugins.problems import ProblemStore
from epiframe.plugins.testing import check_plugin


def test_checks(make_plugin, make_tile, plugin_folder, global_config):
    plugin = make_plugin(text="Hi")
    assert isinstance(plugin, Imported)
    assert plugin.enabled and plugin.config.get("text") == "Hi"
    assert plugin.global_config is global_config
    assert plugin.logger.name == "epiframe.plugins.{name}"
    assert sorted(p.name for p in plugin_folder.iterdir()) == [
        "_plugin.py", "assets", "config.cfg", "default", "pyproject.toml"
    ]
    check_plugin(plugin, make_tile)
    check_plugin(plugin)  # without the tiles


def test_problems_file(make_plugin, plugin_problems_file):
    make_plugin().report_problem("x")
    assert paths.PLUGIN_PROBLEMS_FILE == str(plugin_problems_file)
    assert list(ProblemStore().problems()) == ["{name}"]
""",
    )

    result.assert_outcomes(passed=2)


def test_failed_checks(pytester: pytest.Pytester) -> None:
    broken = PLUGIN.replace('requires = "2.4"', 'requires = "two"') + TILES.replace(
        "[TileSize.SMALL, TileSize.STRIP, TileSize.CELLS]", "[]"
    )
    repository(pytester, broken)
    result = run(
        pytester,
        """
import pytest
from epiframe.config.property import ConfigError
from epiframe.plugins.testing import check_plugin, check_tiles


def test_requires(make_plugin):
    with pytest.raises(AssertionError, match="is not a version"):
        check_plugin(make_plugin())


def test_config(make_plugin):
    plugin = make_plugin(text="")
    plugin.requires = ""
    with pytest.raises(ConfigError):
        check_plugin(plugin)


def test_no_sizes(make_plugin, make_tile):
    with pytest.raises(AssertionError, match="draw_tile without tile_sizes"):
        check_tiles(make_plugin(), make_tile)


def test_resized(make_plugin, make_tile):
    plugin = make_plugin()
    plugin.tile_sizes = lambda: ["small"]
    def draw(tile):
        tile.image = tile.image.resize((5, 5))
    plugin.draw_tile = draw
    with pytest.raises(AssertionError, match="the small tile changed its size"):
        check_tiles(plugin, make_tile)
""",
    )

    result.assert_outcomes(passed=4)


KINDS = """
    seen = []

    def tile_kinds(self):
        from epiframe.tiles.model import TileKind, TileOption
        return [
            TileKind("now", "Now", [TileSize.SMALL]),
            TileKind(
                "days", "Days", [TileSize.STRIP], [TileOption("count", "Days", "3")]
            ),
        ]

    def draw_tile(self, tile):
        self.seen.append((tile.kind, tile.size.value, dict(tile.settings)))
"""


def test_tile_kinds_checked(pytester: pytest.Pytester) -> None:
    repository(pytester, PLUGIN + KINDS)
    result = run(
        pytester,
        """
import pytest
from epiframe.plugins.testing import check_tiles
from epiframe.tiles.model import TileKind, TileSize


def test_every_kind(make_plugin, make_tile):
    plugin = make_plugin()
    check_tiles(plugin, make_tile)
    assert sorted(set(map(str, plugin.seen))) == [
        "('days', 'strip', {'count': '3'})",
        "('now', 'small', {})",
    ]


@pytest.mark.parametrize(
    ("kinds", "message"),
    [
        ([], "draw_tile without tile_kinds"),
        (["now"], "not a TileKind"),
        ([TileKind("a", "A", ["small"])] * 2, "two tile kinds have the same key"),
    ],
)
def test_wrong_kinds(make_plugin, make_tile, kinds, message):
    plugin = make_plugin()
    plugin.tile_kinds = lambda: kinds
    with pytest.raises(AssertionError, match=message):
        check_tiles(plugin, make_tile)


def test_resized(make_plugin, make_tile):
    plugin = make_plugin()
    def draw(tile):
        tile.image = tile.image.resize((5, 5))
    plugin.draw_tile = draw
    with pytest.raises(AssertionError, match="the now small tile changed its size"):
        check_tiles(plugin, make_tile)


def test_make_tile_of_a_kind(make_tile):
    tile = make_tile(TileSize.SMALL, kind="now", settings={"count": "2"})
    assert (tile.kind, tile.settings) == ("now", {"count": "2"})
""",
    )

    result.assert_outcomes(passed=6)


def test_photos_and_tiles(pytester: pytest.Pytester) -> None:
    repository(pytester)
    result = run(
        pytester,
        """
from PIL import Image
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.model import Edge, TileSize
from epiframe.tiles.theme import ThemeName


def test_photos(make_photo):
    photo = make_photo()
    hdmi = make_photo("hdmi", vertical=True, margins=SafeMargins(1, 2, 3, 4))
    with Image.open(photo.path) as image:
        assert (image.size, image.mode) == ((800, 480), "1")
    with Image.open(hdmi.path) as image:
        assert (image.size, image.mode) == ((1024, 600), "RGB")
    assert (photo.horizontal, hdmi.horizontal, hdmi.rotation) == (True, False, 90)
    assert hdmi.margins == SafeMargins(1, 2, 3, 4)
    assert photo.image_magick.binary == "/usr/bin/convert"


def test_tiles(make_tile):
    small = make_tile(TileSize.SMALL, theme=ThemeName.DARK, language="pl")
    strip = make_tile(TileSize.STRIP, Edge.BOTTOM)
    assert small.image.size == (160, 160)
    assert (small.theme.name, small.language, small.edge) == ("dark", "pl", None)
    assert (strip.image.size, strip.edge) == ((800, 160), Edge.BOTTOM)
    assert strip.image.getcolors() == [(800 * 160, (255, 255, 255))]
    cells = make_tile(TileSize.CELLS, cells=(2, 3))
    assert (cells.image.size, cells.cells) == ((320, 480), (2, 3))
""",
    )

    result.assert_outcomes(passed=2)


def test_without_the_ini_option(pytester: pytest.Pytester) -> None:
    repository(pytester, ini=False)
    result = run(pytester, "def test_plugin(make_plugin):\n    make_plugin()\n")

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(
        ["*Set epiframe_plugin in [[]tool.pytest.ini_options]*"]
    )


def test_bind_package_once(tmp_path: Path) -> None:
    bind_package("sample_bound", tmp_path)
    module = sys.modules["sample_bound"]
    bind_package("sample_bound", tmp_path / "other")

    assert sys.modules["sample_bound"] is module
    assert list(module.__path__) == [str(tmp_path)]
    del sys.modules["sample_bound"]


def test_enabled() -> None:
    text = "[General]\nis_enabled = 0\n# is_enabled=0 in a comment\nother=1"

    assert (
        enabled(text)
        == "[General]\nis_enabled=1\n# is_enabled=0 in a comment\nother=1\n"
    )


@pytest.mark.parametrize("display", DISPLAYS.values())
def test_sample_photo(display: Display) -> None:
    image = sample_photo(display)

    assert (image.size, image.mode) == ((display.width, display.height), display.mode)
    assert len(image.convert("RGB").getcolors(100_000) or []) >= 2


def tile(
    size: TileSize, edge: Edge = Edge.RIGHT, cells: tuple[int, int] = (3, 2)
) -> Tile:
    return testing.tile_of(size, edge, LIGHT, "en", cells)


def test_tiles_of_every_size() -> None:
    pixels = {size: tile(size).image.size for size in TileSize}

    cell = testing.CELL
    assert pixels == {
        TileSize.SMALL: (cell, cell),
        TileSize.WIDE: (2 * cell, cell),
        TileSize.LARGE: (2 * cell, 2 * cell),
        TileSize.STRIP: (cell, 3 * cell),  # at the right
        TileSize.CELLS: (3 * cell, 2 * cell),
    }
    tall = tile(TileSize.CELLS, cells=(1, 3))
    assert (tall.image.size, tall.cells) == ((cell, 3 * cell), (1, 3))
    assert tile(TileSize.STRIP, Edge.TOP).cells == (5, 1)
    assert tile(TileSize.WIDE).cells == (2, 1)
    assert tile(TileSize.STRIP).edge is Edge.RIGHT
    assert tile(TileSize.SMALL).edge is None


def test_default_config_folders_in_the_temporary_path(tmp_path: Path) -> None:
    global_config = testing.default_config(tmp_path)

    # not in the folder the tests run in (a plugin checkout)
    assert global_config.get("local_path") == str(tmp_path / "photos")
    assert global_config.get("cache_path") == str(tmp_path / "cache")
    assert not Path("photos").exists()
    assert not Path("cache").exists()
