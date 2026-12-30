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

A kind of tile of a plugin (2.7) has the section of its folder and the kind; a
kind with settings can be placed again, in a section named with a number and
the ``source`` it is a tile of. Its settings start with ``option.``::

    [weather/days]
    size = strip
    edge = bottom

    [info/text]
    size = wide
    column = 0
    row = 2
    option.template = {weekday}, {date}

    [info/text 2]
    source = info/text
    size = small
    column = 4
    row = 0
    option.template = {time:%H:%M}

Columns and rows count from 0 (the WebUI shows them from 1); ``columns`` and
``rows`` (from 1) only with the size ``cells``; ``theme`` is optional
(``tile_theme`` without it). A setting stays on one line: a new line in it is
``\\n``, a backslash ``\\\\``. A section that can't be read is logged and skipped.
"""

import configparser
from pathlib import Path

from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.tiles.model import Edge, Placement, TileSize
from epiframe.tiles.theme import ThemeName

LAYOUT_FILE = "tiles.cfg"
OPTION = "option."  # the settings of a placed tile
ESCAPES = (("\\", "\\\\"), ("\n", "\\n"))  # a backslash first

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
    for name in parser.sections():
        section = parser[name]
        source = section.get("source", name)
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
                    _settings(section),
                )
            )
        except ValueError as error:
            log.error(f"Tile of {source} skipped in {path}: {error}")
    return placements


def _settings(section: configparser.SectionProxy) -> tuple[tuple[str, str], ...]:
    return tuple(
        (key.removeprefix(OPTION), _unescaped(value))
        for key, value in section.items()
        if key.startswith(OPTION)
    )


def _theme(value: str) -> ThemeName | None:
    return ThemeName(value) if value else None


def write_layout(path: Path, placements: list[Placement]) -> None:
    lines: list[str] = []
    names: set[str] = set()
    for placement in placements:
        lines += _lines(placement, _section(placement.source, names))
    path.parent.mkdir(parents=True, exist_ok=True)  # the weather tile, no plugins
    write_text_atomic(path, "\n".join(lines))


def _lines(placement: Placement, name: str) -> list[str]:
    """The section ``name`` of ``placement``, an empty line after it."""
    lines = [f"[{name}]"]
    if name != placement.source:
        lines.append(f"source = {placement.source}")
    lines += [f"size = {placement.size}", *_where(placement)]
    if placement.theme:
        lines.append(f"theme = {placement.theme}")
    return [*lines, *(_option(key, value) for key, value in placement.settings), ""]


def _where(placement: Placement) -> list[str]:
    """The edge of a strip, else the cell (and the size of a cells tile)."""
    if placement.size is TileSize.STRIP:
        return [f"edge = {placement.edge}"]
    lines = [f"column = {placement.column}", f"row = {placement.row}"]
    if placement.size is TileSize.CELLS:
        lines += [f"columns = {placement.columns}", f"rows = {placement.rows}"]
    return lines


def _section(source: str, names: set[str]) -> str:
    """The first free section name of ``source``: ``source``, ``source 2``, ..."""
    name, number = source, 1
    while name in names:
        number += 1
        name = f"{source} {number}"
    names.add(name)
    return name


def _option(key: str, value: str) -> str:
    """A setting on one line (``tiles.cfg`` comments a line that starts with
    ``#``, and drops the spaces at the start of a line)."""
    for plain, escaped in ESCAPES:
        value = value.replace(plain, escaped)
    return f"{OPTION}{key} = {value}"


def _unescaped(value: str) -> str:
    """The value :func:`_option` wrote."""
    parts = value.split("\\\\")
    return "\\".join(part.replace("\\n", "\n") for part in parts)
