import pytest

from epiframe.buttons.settings import (
    SAFE_PINS,
    ButtonSettings,
    display_pins,
    read_buttons,
)
from epiframe.config.changes import ChangeError
from tests.epiframe.service.conftest import MakeFrame

ON = {"use_buttons": "1"}
PIMORONI = {"display_type": "SPI", "epaper_type": "Pimoroni", "display": "inky_e673"}


def test_off_by_default(make_frame: MakeFrame) -> None:
    assert read_buttons(make_frame().config) == ()


def test_default_buttons(make_frame: MakeFrame) -> None:
    buttons = read_buttons(make_frame(**ON).config)

    assert buttons == (
        ButtonSettings("A", 5, "next", ""),
        ButtonSettings("B", 6, "longer", "2"),
    )
    assert str(buttons[0]) == "Button A (GPIO 5)"


def test_command_as_for_the_bot(make_frame: MakeFrame) -> None:
    config = make_frame(**ON, button_a="", button_b=" /Interval  1h 30m ").config

    assert read_buttons(config) == (ButtonSettings("B", 6, "interval", "1h 30m"),)


@pytest.mark.parametrize(
    ("display", "taken", "free"),
    [
        (("HDMI", "Waveshare", "epd7in5_V2"), set(), {8, 17, 24}),
        (("SPI", "Waveshare", "epd7in5_V2"), {8, 17, 18, 24, 25}, {5, 6, 16}),
        (("SPI", "Pimoroni", "inky_e673"), {8, 17, 22, 27}, {5, 6, 16, 24}),
        (("SPI", "Pimoroni", "inky_el133uf1"), {16, 26}, {5, 6, 24, 25}),
    ],
)
def test_display_pins(
    display: tuple[str, str, str], taken: set[int], free: set[int]
) -> None:
    pins = display_pins(*display)

    assert taken <= pins
    assert not free & pins
    assert not set(SAFE_PINS) & pins


def test_all_buttons_of_an_impression(make_frame: MakeFrame) -> None:
    frame = make_frame(**ON, **PIMORONI)

    frame.change_settings({"button_c": "display toggle", "button_d": "poweroff"})

    assert [button.pin for button in read_buttons(frame.config)] == [5, 6, 16, 24]


@pytest.mark.parametrize(
    ("changes", "name", "message"),
    [
        ({"button_d": "next"}, "button_d_pin", "the display uses GPIO 24, free"),
        ({"button_a_pin": "6"}, "button_a_pin", "another button uses GPIO 6"),
        ({"button_a_pin": "28"}, "button_a_pin", "should be <= 27"),
        ({"button_a_pin": "1"}, "button_a_pin", "should be >= 2"),
    ],
)
def test_wrong_pins(
    changes: dict[str, str], name: str, message: str, make_frame: MakeFrame
) -> None:
    frame = make_frame(**ON)  # with a Waveshare display

    with pytest.raises(ChangeError) as caught:
        frame.change_settings(changes)

    assert message in caught.value.errors[name]


def test_pin_of_an_unused_button_may_be_taken(make_frame: MakeFrame) -> None:
    make_frame(**ON).change_settings({"button_c_pin": "5"})
