import subprocess
from pathlib import Path

import pytest

from epiframe.display import pimoroni
from epiframe.display.models import MODELS, TWO_COLOR, Model
from epiframe.display.options import ColorMode, EpaperType
from epiframe.display.waveshare import ALIASES, PARTIAL_DRIVERS
from scripts import displays

INKS = {
    ColorMode.C4: ("RED", "YELLOW"),
    ColorMode.C7: ("RED", "YELLOW", "GREEN", "BLUE"),
}


def method(name: str, *arguments: str) -> str:
    return f"    def {name}({', '.join(('self', *arguments))}):\n        pass\n"


def driver_source(model: Model) -> str:
    """A driver with the size, the colors and the methods of ``model``."""
    planes = ("black", "color") if model.color in TWO_COLOR else ("image",)
    text = f"EPD_WIDTH = {model.size[1]}\nEPD_HEIGHT = {model.size[0]}\n\nclass EPD:\n"
    text += method("display", *planes)
    text += "".join(method(name) for name in ("init", "getbuffer", "sleep"))
    modes = {mode.value for mode in model.extra}
    if "gray4" in modes:
        names = ("init_4Gray", "display_4Gray", "getbuffer_4Gray")
        text += "".join(map(method, names))
    if "fast_full" in modes:
        text += method("init_fast")
    if "partial" in modes:
        recipe = PARTIAL_DRIVERS[model.driver]
        names = ("display_partial", "display_base", recipe.init)
        text += "".join(method(ALIASES[name][0]) for name in names)
    inks = INKS.get(model.color, ())
    return text + "".join(f"    {ink} = 0xFF\n" for ink in inks)


@pytest.fixture
def library(tmp_path: Path) -> Path:
    """Vendor libraries that fit the list."""
    waveshare, inky = tmp_path / "waveshare_epd", tmp_path / "inky"
    waveshare.mkdir()
    inky.mkdir()
    (waveshare / "epdconfig.py").write_text("")
    (waveshare / "epd3in7.py").write_text("")  # left out on purpose
    for model in MODELS:
        if model.maker is EpaperType.WAVESHARE:
            (waveshare / f"{model.driver}.py").write_text(driver_source(model))
    for name in pimoroni.CLASSES:
        sizes = [model.size for model in MODELS if model.driver == name]
        (inky / f"{name}.py").write_text(f"SIZES = {sizes}\n")
    return tmp_path


def test_list_fits(library: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert displays.main(["check", str(library)]) == 0
    message = f"{len(MODELS)} displays, all as in the libraries\n"
    assert capsys.readouterr().out == message


def test_size_of_an_inky_class(library: Path) -> None:
    (library / "inky/what.py").write_text("class What:\n  WIDTH=400\n  HEIGHT=300\n")
    assert displays.check(library) == []


def test_differences(library: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = library / "waveshare_epd"
    (folder / "epd9in9.py").write_text("")
    (folder / "epd1in02.py").unlink()
    wrong = "EPD_WIDTH = 10\nEPD_HEIGHT = 20\nclass EPD:\n    RED = 1\n"
    (folder / "epd1in54.py").write_text(
        wrong + method("display", "black", "red") + method("init_fast")
    )
    (library / "inky/inky_new.py").write_text("")
    (library / "inky/inky_e640.py").write_text("")
    (library / "inky/inky_e673.py").unlink()

    assert displays.main(["check", str(library)]) == 1

    assert capsys.readouterr().out.splitlines() == [
        "epd9in9: not in the list",
        "epd1in02: not in the library",
        "epd1in54: size (200, 200), the driver has (20, 10)",
        "epd1in54: color BW doesn't fit the display method",
        "epd1in54: color BW doesn't fit the 1 inks of the driver",
        "inky_new: not in the list",
        "inky_e640: the library has no size 600x400",
        "inky_e673: not in the library",
    ]


def test_wrong_modes(library: Path) -> None:
    model = next(one for one in MODELS if one.driver == "epd1in54")
    source = driver_source(model) + method("init_fast")
    (library / "waveshare_epd/epd1in54.py").write_text(source)
    assert displays.check(library) == [
        "epd1in54: refresh modes should be ['fast_full']"
    ]


def test_wrong_inky_color(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    multicolor = pimoroni.MULTICOLOR - {"inky_e673"}
    monkeypatch.setattr(pimoroni, "MULTICOLOR", multicolor)
    problem = "inky_e673: color 7 colors doesn't fit the driver"
    assert displays.check(library) == [problem]


def test_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, library: Path
) -> None:
    """The pinned commits, from local repositories instead of GitHub."""
    pins: dict[str, str] = {}
    for maker, package in (("WAVESHARE", "waveshare_epd"), ("INKY", "inky")):
        repository = tmp_path / f"{maker}-origin"
        (repository / "lib").mkdir(parents=True)
        (library / package).rename(repository / "lib" / package)
        git = ["git", "-C", str(repository), "-c", "user.name=t", "-c", "user.email=t"]
        for command in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "library"]):
            subprocess.run([*git, *command], check=True)  # noqa: S603
        pins |= {f"{maker}_REPO": repository.as_uri(), f"{maker}_COMMIT": "HEAD"}
        pins[f"{maker}_PATH"] = f"lib/{package}"
    monkeypatch.setattr(displays, "pin", pins.__getitem__)

    assert displays.main(["check"]) == 0


def test_pin() -> None:
    assert displays.pin("INKY_PATH") == "inky"
    with pytest.raises(SystemExit, match="No OTHER_PATH in"):
        displays.pin("OTHER_PATH")


def test_page_is_up_to_date() -> None:
    """After a change of the list: ``uv run python scripts/displays.py docs``."""
    assert displays.PAGE.read_text(encoding="utf-8") == displays.page()


def test_write_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(displays, "PAGE", tmp_path / "DISPLAYS.md")
    assert displays.main(["docs"]) == 0
    assert (tmp_path / "DISPLAYS.md").read_text(encoding="utf-8") == displays.page()
