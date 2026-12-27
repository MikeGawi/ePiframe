from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest

from epiframe.config.property import ConfigError
from epiframe.plugins.cadence import (
    DEFAULT_FILE,
    Cadence,
    CadenceConfig,
    Mode,
    cadence_file,
    check_hours,
    week,
)

WARSAW = ("52.23", "21.01")
EVENING = datetime(2026, 12, 21, 20)  # a Monday
MORNING = datetime(2026, 12, 21, 9)


@dataclass(frozen=True)
class Stars:
    path: Path
    folder: str = "stars"


def test_week() -> None:
    assert week("22:00") == ["22:00"] * 7
    assert week("sunset, -, 1:00, 2:00, 3:00, 4:00, 5:00")[:2] == ["sunset", "-"]
    with pytest.raises(ValueError, match="one time or 7"):
        week("1:00,2:00")
    with pytest.raises(ValueError, match="does not match"):
        week("late")


@pytest.mark.parametrize(
    "values", [["", ""], [" ", ""], ["22:00", "6:00"], ["sunset", "-"]]
)
def test_right_hours(values: list[str]) -> None:
    check_hours(values)


@pytest.mark.parametrize(
    ("values", "message"),
    [
        (["22:00", ""], "both needed"),
        (["", "6:00"], "both needed"),
        (["22:00", "1:00,2:00"], "one time or 7"),
    ],
)
def test_wrong_hours(values: list[str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_hours(values)


def test_config_is_made_from_the_default(tmp_path: Path) -> None:
    path = tmp_path / "cadence_stars.cfg"

    config = CadenceConfig(path)

    assert path.read_text() == DEFAULT_FILE.read_text()
    assert config.get_sections() == ["Cadence"]
    assert config.get("cadence") == "with"
    config.verify()


def test_config_checks(tmp_path: Path) -> None:
    config = CadenceConfig(tmp_path / "cadence.cfg")
    config.set("cadence", "between")
    config.set("every_photos", "0")
    with pytest.raises(ConfigError, match="every_photos"):
        config.verify()
    config.set("every_photos", "2")
    config.set("cadence_from", "22:00")
    with pytest.raises(ConfigError, match="both needed"):
        config.verify()


def test_cadence_file(tmp_path: Path) -> None:
    plugin = Stars(tmp_path / "plugins" / "stars")

    assert cadence_file(plugin) == tmp_path / "plugins" / "cadence_stars.cfg"


def test_cadence_without_a_file(tmp_path: Path) -> None:
    plugin = Stars(tmp_path / "stars")

    assert Cadence.of(plugin) == Cadence()
    assert not cadence_file(plugin).exists()  # not made at every photo change


def test_cadence_of_a_file(tmp_path: Path) -> None:
    plugin = Stars(tmp_path / "stars")
    config = CadenceConfig(cadence_file(plugin))
    for name, value in {
        "cadence": "instead",
        "every_photos": "5",
        "cadence_from": "sunset",
        "cadence_to": "-",
    }.items():
        config.set(name, value)
    config.save()

    cadence = Cadence.of(plugin)

    assert cadence.mode is Mode.INSTEAD
    assert cadence.every == 5
    assert cadence.hours == (("sunset",) * 7, ("-",) * 7)


def test_active_at_any_time() -> None:
    assert Cadence().active(EVENING, ("", ""))


def test_active_within_its_hours() -> None:
    night = Cadence(hours=(("22:00",) * 7, ("6:00",) * 7))
    after_sunset = Cadence(hours=(("sunset",) * 7, ("sunrise",) * 7))

    assert not night.active(EVENING, ("", ""))
    assert night.active(datetime(2026, 12, 21, 23), ("", ""))
    assert after_sunset.active(EVENING, WARSAW)
    assert not after_sunset.active(MORNING, WARSAW)
    with pytest.raises(ValueError, match="latitude and the longitude"):
        after_sunset.active(EVENING, ("", ""))
