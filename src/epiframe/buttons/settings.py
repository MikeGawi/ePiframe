"""The ``[Buttons]`` settings: the GPIO pin and the command of every button."""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial

from epiframe.config.property import CrossCheck, ValueSource
from epiframe.display.options import DisplayType, EpaperType

NAMES = ("a", "b", "c", "d")
LOWEST_PIN, HIGHEST_PIN = 2, 27  # 0 and 1 are for the EEPROM of a HAT

# the pins (BCM numbers) an e-Paper display takes: SPI, then the maker's own ones
SPI_PINS = frozenset({7, 8, 9, 10, 11})
WAVESHARE_PINS = SPI_PINS | {17, 18, 24, 25}  # reset, power, busy, data/command
PIMORONI_PINS = SPI_PINS | {2, 3, 17, 22, 27}  # I2C, busy, data/command, reset
# Impression 13.3": two chip select pins of its own
IMPRESSION_13 = "inky_el133uf1"
IMPRESSION_13_PINS = PIMORONI_PINS | {16, 26}
# free with every display, and without another common use (1-Wire, serial port; on
# an Inky 12 is the write protection of its EEPROM, 13 the LED of an Impression)
SAFE_PINS = (5, 6, 19, 20, 21, 23)

DISPLAY_ENTRIES = ("display_type", "epaper_type", "display")


@dataclass(frozen=True)
class ButtonSettings:
    name: str  # e.g. "A"
    pin: int  # BCM number
    command: str  # of the command list, e.g. "longer"
    argument: str  # e.g. "2"

    def __str__(self) -> str:
        return f"Button {self.name} (GPIO {self.pin})"


def command_entry(name: str) -> str:
    return f"button_{name}"


def pin_entry(name: str) -> str:
    return f"button_{name}_pin"


def _button(config: ValueSource, name: str) -> ButtonSettings | None:
    command, _, argument = config.get(command_entry(name)).strip().partition(" ")
    if not command:
        return None
    # as for the bot: /next works too
    command = command.removeprefix("/").lower()
    pin = config.getint(pin_entry(name))
    return ButtonSettings(name.upper(), pin, command, argument.strip())


def read_buttons(config: ValueSource) -> tuple[ButtonSettings, ...]:
    """The buttons that do something (none when they are off)."""
    if not config.getint("use_buttons"):
        return ()
    buttons = (_button(config, name) for name in NAMES)
    return tuple(button for button in buttons if button is not None)


def display_pins(display_type: str, epaper_type: str, display: str) -> frozenset[int]:
    """The pins the display takes."""
    if DisplayType.is_hdmi(display_type):
        return frozenset()
    if epaper_type.lower() != EpaperType.PIMORONI.lower():
        return WAVESHARE_PINS
    return IMPRESSION_13_PINS if display == IMPRESSION_13 else PIMORONI_PINS


def _used_pins(commands: Sequence[str], pins: Sequence[str]) -> dict[str, str]:
    """The pins of the buttons with a command."""
    buttons = zip(NAMES, commands, pins, strict=True)
    return {name: pin for name, command, pin in buttons if command.strip()}


def _check_pin(name: str, values: Sequence[str]) -> None:
    """Configuration check of the pin of the button ``name``; ``values``: of the
    display entries, then the command and the pin of every button."""
    display, buttons = values[: len(DISPLAY_ENTRIES)], values[len(DISPLAY_ENTRIES) :]
    used = _used_pins(buttons[::2], buttons[1::2])
    pin = used.pop(name, None)
    if pin is None:  # no command: the pin isn't used
        return
    if int(pin) in display_pins(*display):
        safe = ", ".join(map(str, SAFE_PINS))
        raise ValueError(
            f"the display uses GPIO {pin}, free with every display: {safe}"
        )
    if pin in used.values():
        raise ValueError(f"another button uses GPIO {pin}")


def pin_check(name: str) -> CrossCheck:
    """The check of the pin of the button ``name`` with the other entries."""
    buttons = (entry(other) for other in NAMES for entry in (command_entry, pin_entry))
    return CrossCheck(partial(_check_pin, name), (*DISPLAY_ENTRIES, *buttons))
