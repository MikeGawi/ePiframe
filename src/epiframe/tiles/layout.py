"""The layout of the tiles: ``tiles.cfg`` in the plugins folder.

One section per tile source (the plugin's folder; ``epiframe.weather`` for the
weather stamp), e.g.::

    [calendar]
    size = strip
    edge = right

    [epiframe.weather]
    size = small
    column = 0
    row = 0
    theme = clear

    [spotify]
    size = cells
    column = 1
    row = 0
    columns = 3
    rows = 2

Columns and rows count from 0 (the WebUI shows them from 1); ``columns`` and
``rows`` (from 1) only with the size ``cells``; ``theme`` is optional
(``tile_theme`` without it). A section that can't be read is logged and
skipped.
"""

import configparser
from pathlib import Path

from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.tiles.model import Edge, Placement, TileSize
from epiframe.tiles.theme import ThemeName

LAYOUT_FILE = "tiles.cfg"

log = get_logger("tiles")


def read_layout(path: Path) -> list[Placement]:
    """The placements of ``path`` (none without the file)."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, configparser.Error) as error:
        log.error(f"Can't read the tiles layout {path}: {error}")
        return []
    placements = []
    for source in parser.sections():
        section = parser[source]
        try:
            placements.append(
                Placement(
                    source,
                    TileSize(section.get("size", "")),
                    section.getint("column", 0),
                    section.getint("row", 0),
                    Edge(section.get("edge", Edge.LEFT)),
                    _theme(section.get("theme", "")),
                    section.getint("columns", 1),
                    section.getint("rows", 1),
                )
            )
        except ValueError as error:
            log.error(f"Tile of {source} skipped in {path}: {error}")
    return placements


def _theme(value: str) -> ThemeName | None:
    return ThemeName(value) if value else None


def write_layout(path: Path, placements: list[Placement]) -> None:
    lines: list[str] = []
    for placement in placements:
        lines += [f"[{placement.source}]", f"size = {placement.size}"]
        if placement.size is TileSize.STRIP:
            lines.append(f"edge = {placement.edge}")
        else:
            lines += [f"column = {placement.column}", f"row = {placement.row}"]
        if placement.size is TileSize.CELLS:
            lines += [f"columns = {placement.columns}", f"rows = {placement.rows}"]
        if placement.theme:
            lines.append(f"theme = {placement.theme}")
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)  # the weather tile, no plugins
    write_text_atomic(path, "\n".join(lines))
