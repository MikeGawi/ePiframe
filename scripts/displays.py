#!/usr/bin/env python3
"""The list of supported displays: check it against the vendor libraries and make
``docs/DISPLAYS.md`` from it.

The check reads the drivers of the Waveshare and Pimoroni libraries as text (they
take the GPIO lines on import): every driver is in
:data:`epiframe.display.models.MODELS` or left out on purpose, with the size, the
colors and the refresh modes of the driver. The trade names and red or yellow (a
driver often does both) are written by hand. Without a folder it downloads the
commits pinned in ``install.sh``; CI runs it, and a new pin before a release shows
what is missing in the list::

    uv run python scripts/displays.py check [FOLDER]  # like lib/ of a frame
    uv run python scripts/displays.py docs            # after changing the list
"""

import argparse
import ast
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from epiframe.display import pimoroni, waveshare
from epiframe.display.base import Capability
from epiframe.display.models import LEFT_OUT, MODELS, TWO_COLOR, Model
from epiframe.display.options import ColorMode, EpaperType

REPOSITORY = Path(__file__).resolve().parents[1]
PAGE = REPOSITORY / "docs/DISPLAYS.md"
INSTALLER = REPOSITORY / "install.sh"
MODES = {
    Capability.GRAY4: "4 grays",
    Capability.FAST_FULL: "Fast refresh",
    Capability.PARTIAL: "Partial refresh",
}
MULTICOLOR = (ColorMode.C4, ColorMode.C7)
NOT_DRIVERS = {"epdconfig"}
FETCH = ("fetch", "--quiet", "--depth=1", "--filter=blob:none", "origin")

INTRODUCTION = """\
# Supported displays

<!-- Made by scripts/displays.py from src/epiframe/display/models.py: don't edit -->

Choose the display by its name in *Settings → Display → Choose the display* of the
WebUI: it sets the type, the driver, the colors and the size together. The *Test
pattern* there shows whether they are right. In `config.cfg` set the values of the
tables: `epaper_type` (the maker), `display` (the driver), `epaper_color`,
`image_width` and `image_height`.

* Any HDMI or Composite screen works too: `display_type=HDMI` and its size.
* A display that isn't here may still work with the settings written by hand.
* The displays come from the drivers of the vendor libraries. *Tested* are the ones
  the author checked on a real panel; if yours works, or doesn't, please
  [tell us](https://github.com/MikeGawi/ePiframe/discussions).
* The sizes are the ones of a horizontal frame; a vertical frame keeps them and sets
  `horizontal=0`.
"""


# --------------------------------------------------------------------- library


@dataclass(frozen=True)
class Driver:
    """What the source of a Waveshare driver says."""

    size: tuple[int, int]  # wider than high
    two_color: bool
    inks: int  # of a multicolor panel without black and white, 0: not one
    extra: frozenset[Capability]


def _nothing(*_arguments: object) -> None:
    """A method of the stand-in for a vendor ``EPD`` object."""


def _constants(tree: ast.Module) -> dict[str, object]:
    """The names and attributes that get a constant, with its value."""
    return {
        _name(target): node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        for target in node.targets
    }


def _name(target: ast.expr) -> str:
    return ast.unparse(target).removeprefix("self.")


def _methods(tree: ast.Module) -> dict[str, list[str]]:
    """The methods of the ``EPD`` class with their arguments."""
    methods = [item for item in _epd_body(tree) if isinstance(item, ast.FunctionDef)]
    return {item.name: [arg.arg for arg in item.args.args[1:]] for item in methods}


def _epd_body(tree: ast.Module) -> list[ast.stmt]:
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    return next((node.body for node in classes if node.name == "EPD"), [])


def read_driver(path: Path) -> Driver:
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    constants, methods = _constants(tree), _methods(tree)
    size = (constants.get("EPD_WIDTH"), constants.get("EPD_HEIGHT"))
    width, height = (int(str(side)) for side in size)
    epd = SimpleNamespace(**constants | dict.fromkeys(methods, _nothing))
    capabilities = waveshare.WaveshareDriver(epd, name=path.stem).capabilities
    return Driver(
        size=(max(width, height), min(width, height)),
        two_color=len(methods.get("display", [])) > 1,
        inks=sum(ink in constants for ink in ("RED", "YELLOW", "GREEN", "BLUE")),
        extra=capabilities - {Capability.FULL},
    )


def _waveshare_problems(model: Model, path: Path) -> Iterator[str]:
    driver = read_driver(path)
    if model.size != driver.size:
        yield f"size {model.size}, the driver has {driver.size}"
    if (model.color in TWO_COLOR) != driver.two_color:
        yield f"color {model.color} doesn't fit the display method"
    inks = {ColorMode.C4: 2, ColorMode.C7: 4}.get(model.color, 0)
    if inks != driver.inks:
        yield f"color {model.color} doesn't fit the {driver.inks} inks of the driver"
    if model.extra != driver.extra:
        yield f"refresh modes should be {sorted(map(str, driver.extra))}"


def of_maker(maker: EpaperType) -> list[Model]:
    return [model for model in MODELS if model.maker is maker]


def _unlisted(names: set[str], models: list[Model]) -> Iterator[str]:
    for name in sorted(names - {model.driver for model in models}):
        yield f"{name}: not in the list"


def _compared(
    folder: Path, models: list[Model], compare: Callable[[Model, Path], Iterable[str]]
) -> Iterator[str]:
    """The problems ``compare`` finds in the drivers of ``models``."""
    for model in models:
        path = folder / f"{model.driver}.py"
        problems = compare(model, path) if path.is_file() else ["not in the library"]
        yield from (f"{model.driver}: {problem}" for problem in problems)


def check_waveshare(folder: Path) -> Iterator[str]:
    models = of_maker(EpaperType.WAVESHARE)
    names = {path.stem for path in folder.glob("epd*.py")}
    yield from _unlisted(names - LEFT_OUT.keys() - NOT_DRIVERS, models)
    yield from _compared(folder, models, _waveshare_problems)


def _sizes(path: Path) -> set[tuple[object, ...]]:
    """The pairs of numbers of an Inky module and its width and height: the
    resolutions it knows are among them."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    constants = _constants(tree)
    pairs = {
        tuple(item.value for item in node.elts if isinstance(item, ast.Constant))
        for node in ast.walk(tree)
        if isinstance(node, ast.Tuple)
    }
    return pairs | {(constants.get("WIDTH"), constants.get("HEIGHT"))}


def _pimoroni_problems(model: Model, path: Path) -> Iterator[str]:
    if model.size not in _sizes(path):
        yield f"the library has no size {model.size_text}"
    if (model.color in MULTICOLOR) != (model.driver in pimoroni.MULTICOLOR):
        yield f"color {model.color} doesn't fit the driver"


def check_pimoroni(folder: Path) -> Iterator[str]:
    models = of_maker(EpaperType.PIMORONI)
    names = {path.stem for path in folder.glob("inky_*.py")}
    yield from _unlisted(names | pimoroni.CLASSES.keys(), models)
    yield from _compared(folder, models, _pimoroni_problems)


def check(folder: Path) -> list[str]:
    """The differences between the list and the libraries in ``folder``."""
    return [
        *check_waveshare(folder / waveshare.PACKAGE),
        *check_pimoroni(folder / pimoroni.PACKAGE),
    ]


def pin(name: str) -> str:
    """The value of a variable of ``install.sh``."""
    found = re.search(rf'^{name}="(.+)"$', INSTALLER.read_text(), re.M)
    if found is None:
        raise SystemExit(f"No {name} in {INSTALLER.name}!")
    return found[1]


def download(folder: Path) -> None:
    """The libraries of the commits pinned in ``install.sh`` into ``folder``."""
    for maker, package in (
        ("WAVESHARE", waveshare.PACKAGE),
        ("INKY", pimoroni.PACKAGE),
    ):
        clone = folder / maker
        git = ["git", "-C", str(clone)]
        for command in (
            ["git", "init", "--quiet", str(clone)],
            [*git, "remote", "add", "origin", pin(f"{maker}_REPO")],
            [*git, "config", "remote.origin.promisor", "true"],
            [*git, *FETCH, pin(f"{maker}_COMMIT")],
            [*git, "checkout", "--quiet", "FETCH_HEAD", "--", pin(f"{maker}_PATH")],
        ):
            subprocess.run(command, check=True)  # noqa: S603 - git with our pins
        (clone / pin(f"{maker}_PATH")).rename(folder / package)


def check_pinned() -> list[str]:
    with tempfile.TemporaryDirectory() as folder:
        download(Path(folder))
        return check(Path(folder))


# ------------------------------------------------------------------------ page


def _row(cells: Iterable[str]) -> str:
    return f"| {' | '.join(cells)} |\n"


def _cells(model: Model, modes: Iterable[Capability]) -> list[str]:
    marks = [*(mode in model.extra for mode in modes), model.tested]
    settings = [f"`{model.driver}`", model.color.value, model.size_text]
    return [model.name, *settings, *("yes" if mark else "" for mark in marks)]


def _table(maker: EpaperType) -> str:
    modes = MODES if maker is EpaperType.WAVESHARE else {}
    titles = ["Display", "`display`", "`epaper_color`", "Size", *modes.values()]
    rows = [[*titles, "Tested"], ["---"] * (len(titles) + 1)]
    rows += [_cells(model, modes) for model in of_maker(maker)]
    return f"\n## {maker}\n\n{''.join(map(_row, rows))}"


def page() -> str:
    """The content of ``docs/DISPLAYS.md``."""
    left_out = [f"* `{name}`: {reason}.\n" for name, reason in LEFT_OUT.items()]
    return "".join(
        [
            INTRODUCTION,
            _table(EpaperType.WAVESHARE),
            "\nNot supported:\n\n",
            *left_out,
            _table(EpaperType.PIMORONI),
            "\nThe Spectra 6 panels have 6 colors: set `epaper_color` to `7 colors`.\n",
        ]
    )


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    checking = commands.add_parser("check", help="compare the list with the libraries")
    checking.add_argument("folder", type=Path, nargs="?", help="default: download them")
    commands.add_parser("docs", help=f"write {PAGE.name}")
    options = parser.parse_args(arguments)
    if options.command == "docs":
        PAGE.write_text(page(), encoding="utf-8")
        return 0
    problems = check(options.folder) if options.folder else check_pinned()
    print("\n".join(problems) or f"{len(MODELS)} displays, all as in the libraries")
    return 1 if problems else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
