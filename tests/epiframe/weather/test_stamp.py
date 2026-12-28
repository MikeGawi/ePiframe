import hashlib
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops

from epiframe.processing.orientation import Position, SafeMargins
from epiframe.weather.openweather import Weather, WeatherError
from epiframe.weather.stamp import (
    ICONS,
    FontColor,
    StampSettings,
    draw_stamp,
    round_half_up,
    stamp_width,
    temperature_text,
)

ASSETS = Path(__file__).with_name("assets")
# results of the 1.x WeatherStampManager.compose for a matrix of settings; the
# temperatures are ones where 1.x (always up) and round_half_up agree
CASES_1X: list[dict[str, Any]] = json.loads((ASSETS / "stamp_1x.json").read_text())
# every icon code of https://openweathermap.org/weather-conditions
OPENWEATHER_ICONS = {
    f"{number}{time}"
    for number in ("01", "02", "03", "04", "09", "10", "11", "13", "50")
    for time in "dn"
}


class Config:
    def __init__(self, **values: str) -> None:
        self.values = (
            dict.fromkeys(
                (
                    "safe_margin_left",
                    "safe_margin_top",
                    "safe_margin_right",
                    "safe_margin_bottom",
                ),
                "0",
            )
            | {"photo_area": "whole"}
            | values
        )

    def get(self, name: str) -> str:
        return self.values[name]

    def getint(self, name: str) -> int:
        return int(self.values[name])


def base_image(mode: str) -> Image.Image:
    """The input image used when recording 1.x."""
    image = Image.new("RGB", (200, 120))
    image.putdata(
        [
            ((x * 3) % 256, (y * 2) % 256, ((x + y) * 5) % 256)
            for y in range(120)
            for x in range(200)
        ]
    )
    return image.convert(mode)


def case_id(case: dict[str, Any]) -> str:
    keys = ("mode", "position", "color", "horizontal", "rotation", "units", "temp")
    return "-".join(str(case[key]) for key in keys) + f"-{case['icon']}-{case['font']}"


@pytest.mark.parametrize("case", CASES_1X, ids=case_id)
def test_matches_1x(tmp_path: Path, case: dict[str, Any]) -> None:
    path = tmp_path / "photo.bmp"
    base_image(case["mode"]).save(path)
    settings = StampSettings(
        font_size=case["font"],
        color=FontColor(case["color"]),
        position=Position(case["position"]),
        horizontal=case["horizontal"],
        rotation=case["rotation"],
    )

    draw_stamp(path, Weather(case["temp"], case["icon"]), case["units"], settings)

    with Image.open(path) as result:
        assert result.mode == case["result"]["mode"]
        assert list(result.size) == case["result"]["size"]
        digest = hashlib.sha256(result.tobytes()).hexdigest()
        assert digest == case["result"]["digest"]


def test_recorded_temperatures_round_the_same() -> None:
    # 1.x rounded up: the recordings are only comparable where the rules agree
    for case in CASES_1X:
        assert math.ceil(case["temp"]) == round_half_up(case["temp"])


def test_unknown_icon_leaves_the_photo(tmp_path: Path) -> None:
    path = tmp_path / "photo.bmp"
    base_image("RGB").save(path)
    before = path.read_bytes()

    with pytest.raises(WeatherError, match="Unknown weather icon '99x'"):
        draw_stamp(
            path,
            Weather(1, "99x"),
            "metric",
            StampSettings(20, FontColor.WHITE, Position.TOP_LEFT),
        )

    assert path.read_bytes() == before


def test_every_openweather_icon_has_a_glyph() -> None:
    assert set(ICONS) == OPENWEATHER_ICONS


@pytest.mark.parametrize(
    ("temperature", "degrees"),
    [
        (0.0, 0),
        (0.49, 0),
        (0.5, 1),
        (0.99, 1),
        (20.2, 20),
        (20.5, 21),  # round() would give 20 (halves to even)
        (21.5, 22),
        (99.5, 100),
        (-0.4, 0),
        (-0.49, 0),
        (-0.5, -1),  # halves away from zero
        (-0.51, -1),
        (-3.4, -3),
        (-3.5, -4),
        (-3.6, -4),
    ],
)
def test_round_half_up(temperature: float, degrees: int) -> None:
    assert round_half_up(temperature) == degrees


@pytest.mark.parametrize(
    ("temperature", "units", "text"),
    [
        (20.2, "metric", "20\u00b0C"),
        (20.5, "metric", "21\u00b0C"),
        (-0.4, "metric", "0\u00b0C"),  # no "-0"
        (-0.5, "metric", "-1\u00b0C"),
        (-3.6, "imperial", "-4\u00b0F"),
        (70.0, "imperial", "70\u00b0F"),
    ],
)
def test_temperature_text(temperature: float, units: str, text: str) -> None:
    assert temperature_text(temperature, units) == text


def test_positions() -> None:
    assert Position.values() == [0, 1, 2, 3]
    assert [(p.right, p.bottom) for p in Position] == [
        (False, False),
        (True, False),
        (False, True),
        (True, True),
    ]
    # config values compare as strings
    assert str(Position.BOTTOM_LEFT) == "2"


def test_font_colors() -> None:
    assert FontColor.values() == ["white", "black"]
    assert FontColor.WHITE.opposite == FontColor.BLACK
    assert FontColor.BLACK.opposite == FontColor.WHITE


def test_settings_from_config() -> None:
    config = Config(
        font="24",
        font_color="black",
        position="3",
        horizontal="0",
        rotation="270",
        turned="1",
    )

    # turned is for horizontal frames only
    assert StampSettings.from_config(config) == StampSettings(
        24, FontColor.BLACK, Position.BOTTOM_RIGHT, horizontal=False, rotation=270
    )


def test_settings_of_a_turned_frame() -> None:
    config = Config(
        font="24",
        font_color="black",
        position="0",
        horizontal="1",
        rotation="90",
        turned="1",
    )

    assert StampSettings.from_config(config).turned is True


def test_turned_frame_gets_the_stamp_upside_down(tmp_path: Path) -> None:
    # the photo of a frame mounted upside down is stored turned by 180 degrees:
    # the stamp must be too (1.x drew it upright in the wrong corner)
    normal, turned = tmp_path / "normal.bmp", tmp_path / "turned.bmp"
    base_image("RGB").save(normal)
    base_image("RGB").rotate(180).save(turned)
    weather = Weather(21.0, "01d")
    settings = StampSettings(20, FontColor.WHITE, Position.TOP_LEFT)

    draw_stamp(normal, weather, "metric", settings)
    draw_stamp(turned, weather, "metric", replace(settings, turned=True))

    with Image.open(normal) as upright, Image.open(turned) as stored:
        assert stored.rotate(180).tobytes() == upright.tobytes()


@pytest.mark.parametrize("position", list(Position))
@pytest.mark.parametrize(
    ("horizontal", "rotation", "turned"),
    [(True, 90, False), (True, 90, True), (False, 90, False), (False, 270, False)],
)
def test_safe_margins(
    tmp_path: Path, position: Position, horizontal: bool, rotation: int, turned: bool
) -> None:
    path = tmp_path / "photo.bmp"
    before = Image.new("RGB", (300, 200), "gray")
    before.save(path)
    margins = SafeMargins(35, 25, 45, 30)
    settings = StampSettings(
        24, FontColor.WHITE, position, horizontal, rotation, turned, margins
    )
    draw_stamp(path, Weather(21, "01d"), "metric", settings)
    with Image.open(path) as after:
        diff = ImageChops.difference(
            settings.orientation.upright(before), settings.orientation.upright(after)
        )
        box = diff.getbbox()
        assert box is not None
        left, top, right, bottom = margins.bounds(diff.size)
        assert left <= box[0] < box[2] <= right
        assert top <= box[1] < box[3] <= bottom


def test_stamp_skips_an_area_that_is_too_small(tmp_path: Path) -> None:
    path = tmp_path / "photo.bmp"
    Image.new("RGB", (100, 80), "white").save(path)
    before = path.read_bytes()
    settings = StampSettings(
        24, FontColor.WHITE, Position.TOP_RIGHT, margins=SafeMargins(left=99)
    )
    draw_stamp(path, Weather(21, "01d"), "metric", settings)
    assert path.read_bytes() == before


def test_font_names_of_older_versions() -> None:
    """Plugins written for ePiframe 2.0-2.3 import them."""
    from epiframe import fonts  # noqa: PLC0415
    from epiframe.weather.stamp import FONTS, TEXT_FONT, WEATHER_FONT  # noqa: PLC0415

    assert (FONTS, TEXT_FONT, WEATHER_FONT) == (
        fonts.FOLDER,
        fonts.REGULAR,
        fonts.WEATHER_ICONS,
    )
    assert TEXT_FONT.is_file()
    assert WEATHER_FONT.is_file()


def test_forecast_mark() -> None:
    assert temperature_text(3.4, "metric", forecast=True) == "~3°C"


def test_stamp_width() -> None:
    sunny = Weather(21, "01d")

    narrow = stamp_width(sunny, "metric", 20)

    assert 40 < narrow < stamp_width(Weather(-21, "01d"), "metric", 20)
    assert stamp_width(sunny, "metric", 40) > narrow
    assert stamp_width(Weather(21, "??"), "metric", 20) < narrow  # no icon
