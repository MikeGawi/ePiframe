"""Draws the tiles of the layout on the converted photo.

The photo is turned upright, each tile source draws its tile on its part of it
(RGB), and the photo goes back to the stored orientation and the colors of the
converted file (a black and white or a palette BMP keeps its colors: no new
dithering, apart from the pictures in the tiles: ``Tile.pictures``). A tile
that fails is logged and left out; the photo is shown anyway.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image

from epiframe.core.logs import get_logger
from epiframe.photos.model import Photo
from epiframe.plugins.problems import ProblemStore
from epiframe.processing.orientation import Orientation, SafeMargins
from epiframe.tiles.grid import Box, Grid, Settings, problems, valid
from epiframe.tiles.layout import LAYOUT_FILE, read_layout
from epiframe.tiles.model import (
    Edge,
    PhotoArea,
    Placement,
    Tile,
    TileKind,
    TileOption,
    TileSize,
    defaults,
    kind_key,
)
from epiframe.tiles.theme import Theme

if TYPE_CHECKING:
    from epiframe.plugins.base import Plugin

log = get_logger("tiles")


@dataclass(frozen=True)
class TileSource:
    """Something that draws a tile: a plugin (``key`` = its folder) or a kind of
    tile of a plugin (``key`` = :func:`~epiframe.tiles.model.kind_key`, ``kind``
    its key, ``options`` the settings of one placed tile)."""

    key: str
    name: str
    sizes: list[TileSize]
    draw: Callable[[Tile], None]
    kind: str = ""
    options: Sequence[TileOption] = ()

    @property
    def several(self) -> bool:
        """Whether it can be placed more than once (its tiles have settings)."""
        return bool(self.options)

    def settings(self, placement: Placement) -> dict[str, str]:
        """The values of the options of ``placement`` (the defaults where it has
        none; settings of no option left out)."""
        return defaults(self.options) | {
            name: value
            for name, value in placement.settings
            if name in {one.name for one in self.options}
        }


def plugin_sources(plugins: Iterable["Plugin"]) -> list[TileSource]:
    """The tile sources of the enabled plugins that draw tiles: one per plugin,
    or one per kind of a plugin with tile kinds."""
    sources = []
    for plugin in plugins:
        try:
            sources += _sources_of(plugin)
        except Exception as error:
            log.error(f"Plugin {plugin.name} has wrong tiles: {error!r}")
    return sources


def _sources_of(plugin: "Plugin") -> list[TileSource]:
    draw = _reported(plugin)
    if not plugin.implements("tile_kinds"):
        sizes = [TileSize(size) for size in plugin.tile_sizes()]
        return [TileSource(plugin.folder, plugin.name, sizes, draw)] if sizes else []
    return [
        TileSource(
            kind_key(plugin.folder, kind.key),
            f"{plugin.name}: {kind.name}",
            list(kind.sizes),
            draw,
            kind.key,
            kind.options,
        )
        for kind in _kinds_of(plugin)
    ]


def _kinds_of(plugin: "Plugin") -> list[TileKind]:
    kinds = list(plugin.tile_kinds())
    if not all(isinstance(kind, TileKind) for kind in kinds):
        raise TypeError("tile_kinds() must give TileKind objects")
    keys = [kind.key for kind in kinds]
    if len(set(keys)) != len(keys):
        raise ValueError("two tile kinds have the same key")
    return kinds


def _reported(plugin: "Plugin") -> Callable[[Tile], None]:
    """``draw_tile`` of ``plugin``; an exception is a problem of the plugin until
    the tile is drawn again."""

    def draw(tile: Tile) -> None:
        try:
            plugin.draw_tile(tile)
        except Exception as error:
            ProblemStore().report(plugin, f"The tile failed: {error!r}", by_core=True)
            raise
        ProblemStore().succeeded(plugin, by_core=True)

    return draw


class FrameTiles:
    """The tiles of the frame of ``config`` from the layout in ``folder``."""

    def __init__(
        self,
        config: Settings,
        sources: list[TileSource],
        folder: Path,
        layout: list[Placement] | None = None,
        area: PhotoArea | None = None,
    ) -> None:
        """``layout`` and the photo ``area``: instead of the saved ones (a
        preview)."""
        self.config = config
        self.grid = Grid.from_config(config)
        self.orientation = Orientation.from_config(config)
        self.sources = {source.key: source for source in sources}
        self.layout = read_layout(folder / LAYOUT_FILE) if layout is None else layout
        self.area = area or PhotoArea.from_config(config)
        self.problems = self._layout_problems() + self._area_problems()
        self.placements = valid(self.grid, self.layout, self._sizes(), self._options())

    def _sizes(self) -> dict[str, list[TileSize]]:
        return {key: source.sizes for key, source in self.sources.items()}

    def _options(self) -> dict[str, Sequence[TileOption]]:
        return {key: source.options for key, source in self.sources.items()}

    def _layout_problems(self) -> list[str]:
        names = {key: source.name for key, source in self.sources.items()}
        return problems(self.grid, self.layout, self._sizes(), names, self._options())

    def _area_problems(self) -> list[str]:
        if self.grid.area_fits(self.area):
            return []
        grid = self.grid
        return [
            f"photo area: outside the grid of {grid.columns} x {grid.rows} cells"
            " (the whole display)"
        ]

    def reserved(self) -> SafeMargins:
        """The edges of the display left out of the photo: outside the photo area
        and the strips that touch it."""
        return self.grid.reserved(self.placements, self.area)

    def draw(self, path: Path, photo: Photo | None) -> None:
        """Draw the tiles on the converted photo file ``path`` (in place)."""
        for problem in self.problems:
            log.warning(f"Tile left out: {problem}")
        if not self.placements:
            return
        with Image.open(path) as stored:
            mode = stored.mode
            palette = stored.copy() if mode == "P" else None
            image = self.orientation.upright(stored).convert("RGB")
        pictures = self.draw_on(image, photo)
        converted = in_mode(image, mode, palette)
        for box in pictures:
            part = in_mode(image.crop(box), mode, palette, dither=True)
            converted.paste(part, box[:2])
        self.orientation.stored(converted).save(path)

    def draw_on(self, image: Image.Image, photo: Photo | None) -> list[Box]:
        """Draw the tiles on the upright RGB ``image``; return the boxes of their
        pictures (in ``image``)."""
        pictures: list[Box] = []
        for placement in self.placements:
            box = self.grid.box(placement)
            tile = self._tile(image.crop(box), placement, photo)
            if _draw(image, box, tile, self.sources[placement.source]):
                pictures += [_moved(picture, box) for picture in tile.pictures]
        return pictures

    def _tile(
        self, image: Image.Image, placement: Placement, photo: Photo | None
    ) -> Tile:
        strip = placement.size is TileSize.STRIP
        edge: Edge | None = placement.edge if strip else None
        theme = Theme.from_config(self.config, placement.theme)
        language = self.config.get("language")
        cells = self.grid.span(placement)
        source = self.sources[placement.source]
        return Tile(
            image,
            placement.size,
            edge,
            photo,
            theme,
            language,
            cells=cells,
            kind=source.kind,
            settings=source.settings(placement),
        )


def _draw(image: Image.Image, box: Box, tile: Tile, source: TileSource) -> bool:
    """Draw ``tile`` into ``box`` of ``image``; return whether it is there."""
    try:
        source.draw(tile)
    except Exception as error:
        log.error(f"Tile of {source.name} failed: {error!r}")
        return False
    size = (box[2] - box[0], box[3] - box[1])
    if tile.image.size != size:
        log.error(
            f"Tile of {source.name} left out: it is {tile.image.size}, not {size}"
        )
        return False
    image.paste(tile.image.convert("RGB"), box[:2])
    return True


def _moved(picture: Box, tile: Box) -> Box:
    """``picture`` (in the tile) in the photo, cut to the tile."""
    left, top, right, bottom = tile
    x0, y0, x1, y1 = picture
    return (
        min(max(left + x0, left), right),
        min(max(top + y0, top), bottom),
        min(max(left + x1, left), right),
        min(max(top + y1, top), bottom),
    )


def in_mode(
    image: Image.Image,
    mode: str,
    palette: Image.Image | None,
    *,
    dither: bool = False,
) -> Image.Image:
    """``image`` in the colors of the converted file (without dithering unless
    ``dither``)."""
    method = Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE
    if palette is not None:
        return image.quantize(palette=palette, dither=method)
    if mode == "RGB":
        return image
    return image.convert(mode, dither=method)
