import pytest

from epiframe.display.options import Background, ColorMode, DisplayType, EpaperType


def test_color_mode_values_in_webui_order() -> None:
    assert ColorMode.values() == [
        "BW",
        "BW+Red",
        "BW+Yellow",
        "4 grays",
        "4 colors",
        "7 colors",
        "Other",
    ]


def test_background_values() -> None:
    assert Background.values() == ["black", "white", "photo", "crop", "auto"]


def test_options_compare_as_strings() -> None:
    # config values are plain strings, 1.x code compares and looks them up directly
    config_value: str = "BW+Red"
    assert config_value == ColorMode.BWR
    colors: dict[str, str] = {ColorMode.BW: "black"}
    assert colors["BW"] == "black"
    assert ColorMode.C7.lower() == "7 colors"
    assert f"{Background.CROP}" == "crop"


def test_display_type_values() -> None:
    assert DisplayType.values() == ["SPI", "HDMI"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [("HDMI", True), ("hdmi", True), ("SPI", False), ("", False), (None, False)],
)
def test_display_type_is_hdmi(value: str | None, expected: bool) -> None:
    assert DisplayType.is_hdmi(value) is expected


def test_epaper_type_values() -> None:
    assert EpaperType.values() == ["Waveshare", "Pimoroni"]
