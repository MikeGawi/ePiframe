from pathlib import Path

import pytest

from epiframe.config import paths
from epiframe.display.factory import create_display
from epiframe.display.hdmi import HdmiDisplay
from epiframe.display.pimoroni import PimoroniDisplay
from epiframe.display.waveshare import WaveshareDisplay

DEFAULTS = {
    "display_type": "SPI",
    "epaper_type": "Waveshare",
    "epaper_color": "BW",
    "display": "epdfake",
    "clear_display": "1",
    "tty": "3",
    "fbi_bin_path": "/usr/bin/fbi",
    "background_color": "black",
    "pimoroni_saturation": "0.5",
    "busy_icon": "0",
    "offline_icon": "0",
    "error_icon": "0",
    "fast_refresh": "0",
    "max_partial_area": "0",
}


class Config:
    def __init__(self, **values: str) -> None:
        self.values = DEFAULTS | values

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


@pytest.fixture(autouse=True)
def library_dir(library: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paths, "LIBRARY_DIR", str(library))


@pytest.mark.parametrize("display_type", ["HDMI", "hdmi"])
def test_hdmi(display_type: str) -> None:
    display = create_display(Config(display_type=display_type))

    assert isinstance(display, HdmiDisplay)
    assert display._viewer == "/usr/bin/fbi"
    assert display._tty == 3


def test_waveshare() -> None:
    display = create_display(Config(epaper_color="BW+Red"))

    assert isinstance(display, WaveshareDisplay)
    assert display._color == "BW+Red"
    assert display._clear is True
    assert display._fast is False
    assert display._base is False


@pytest.mark.parametrize(
    ("settings", "prepared"),
    [
        ({}, False),
        ({"error_icon": "1"}, True),
        ({"error_icon": "1", "fast_refresh": "1"}, True),
        ({"max_partial_area": "30"}, True),
        # the overlays don't turn the fast refresh off
        ({"max_partial_area": "30", "fast_refresh": "1"}, False),
        ({"max_partial_area": "30", "epaper_color": "4 grays"}, False),
    ],
)
def test_waveshare_prepared_for_the_partial_refresh(
    library: Path, settings: dict[str, str], prepared: bool
) -> None:
    # a driver with the partial refresh that needs display_Base
    (library / "waveshare_epd" / "epd2in9_V3.py").write_text(
        "from .epdfake import EPD as Base\n\n\n"
        "class EPD(Base):\n"
        "    def display_Base(self, buffer):\n"
        "        pass\n\n"
        "    def display_Partial(self, buffer):\n"
        "        pass\n"
    )

    display = create_display(Config(display="epd2in9_V3", **settings))

    assert isinstance(display, WaveshareDisplay)
    assert display._base is prepared


def test_waveshare_fast_refresh(library: Path) -> None:
    (library / "waveshare_epd" / "epdfast.py").write_text(
        "from .epdfake import EPD as Base\n\n\n"
        "class EPD(Base):\n"
        "    def init_fast(self):\n"
        "        return 0\n"
    )

    display = create_display(Config(display="epdfast"), fast=True)

    assert isinstance(display, WaveshareDisplay)
    assert display._fast is True


@pytest.mark.parametrize("epaper_type", ["Pimoroni", "pimoroni"])
def test_pimoroni(epaper_type: str) -> None:
    display = create_display(
        Config(epaper_type=epaper_type, display="inky_uc8159", clear_display="0")
    )

    assert isinstance(display, PimoroniDisplay)
    assert display._saturation == 0.5
    assert display._border_black is True
    assert display._clear is False
