from pathlib import Path
from unittest.mock import patch

import pytest

from epiframe.config import manager, paths
from epiframe.config.changes import Change, ChangeError, change
from epiframe.config.manager import ConfigManager
from epiframe.config.property import Choice
from epiframe.config.secrets import HIDDEN, shown_value

TOKEN = "123:secret"  # noqa: S105 (test token)


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ConfigManager:
    monkeypatch.chdir(tmp_path)
    return ConfigManager(tmp_path / "config.cfg", paths.CONFIG_FILE_DEFAULT)


def errors(config: ConfigManager, values: dict[str, Choice]) -> dict[str, str]:
    with pytest.raises(ChangeError) as raised:
        change(config, values)
    return raised.value.errors


@pytest.mark.parametrize(
    ("name", "value", "text"),
    [
        ("randomize", True, "1"),
        ("allow_triggers", False, "0"),
        ("allow_triggers", "off", "0"),
        ("slide_interval", 1800, "1800"),
        ("slide_interval", " 1800 ", "1800"),
        ("sorting", "desc", "desc"),
        ("photos_from", "2019-01-01 00:00:00", "2019-01-01 00:00:00"),
    ],
)
def test_change(config: ConfigManager, name: str, value: Choice, text: str) -> None:
    assert change(config, {name: value}) == Change([name])

    assert config.get(name) == text
    assert config.unsaved  # the caller saves it


def test_same_value_is_not_a_change(config: ConfigManager) -> None:
    same = int(config.get("slide_interval"))

    assert change(config, {"slide_interval": same}) == Change()
    assert not config.unsaved


def test_restart(config: ConfigManager) -> None:
    done = change(config, {"web_port": 8080, "contrast": 0})

    assert done == Change(["web_port", "contrast"], ["web_port"])


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"what": 1}, {"what": "Unknown setting 'what'!"}),
        (
            {"slide_interval": True},
            {"slide_interval": "slide_interval configuration entry is not an on/off"
             " switch!"},
        ),
        (
            {"interval_mult_hotword": "a\nuse_web=0"},
            {"interval_mult_hotword": "interval_mult_hotword configuration entry should"
             " be a single line!"},
        ),
        (
            {"slide_interval": 5, "contrast": 500, "brightness": 1},
            {
                "slide_interval": "slide_interval configuration entry should be >="
                " 180!",
                "contrast": "contrast configuration entry should be <= 100!",
            },
        ),
        # only the wrong switch, not every entry that depends on it
        (
            {"show_weather": "maybe"},
            {"show_weather": "show_weather configuration entry is not a boolean (0 or"
             " 1) value!"},
        ),
    ],
)  # fmt: skip
def test_errors(
    config: ConfigManager, values: dict[str, Choice], expected: dict[str, str]
) -> None:
    assert errors(config, values) == expected


def test_not_used_entry_is_checked(config: ConfigManager) -> None:
    assert config.get("show_weather") == "0"

    assert list(errors(config, {"font": 1})) == ["font"]


def test_not_used_entry_may_be_emptied(config: ConfigManager) -> None:
    config.set("lat", "53.2")

    assert change(config, {"lat": ""}).changed == ["lat"]


def test_entries_that_depend_on_the_change_are_checked(config: ConfigManager) -> None:
    assert list(errors(config, {"show_weather": True})) == ["apikey", "lat", "lon"]


def test_sun_needs_the_coordinates(config: ConfigManager) -> None:
    sunrise: dict[str, Choice] = {"start_times": ",".join(["sunrise"] * 7)}

    assert list(errors(config, sunrise)) == ["start_times"]
    assert change(config, {**sunrise, "lat": "52.23", "lon": "21.01"}).warnings == {}
    # emptied with the weather off, but the working hours need it
    assert "start_times" in errors(config, {"lat": ""})


def test_entries_checked_together(config: ConfigManager) -> None:
    config.set("photos_to", "2018-01-01 00:00:00")

    wrong = errors(config, {"photos_from": "2019-01-01 00:00:00"})

    assert list(wrong) == ["photos_from"]


def test_warning(config: ConfigManager) -> None:
    for name in ("show_weather", "apikey", "lat", "lon"):
        config.set(name, "1")
    config.set("position", config.get("icons_position"))

    done = change(config, {"busy_icon": True})

    assert done.changed == ["busy_icon"]
    assert "same corner" in done.warnings["icons_position"]


def test_other_entries_are_not_checked(config: ConfigManager) -> None:
    """E.g. the token of the bot: its check asks Telegram."""
    config.set("use_telebot", "1")
    config.set("token", TOKEN)
    config.set("fbi_bin_path", "/missing")

    with patch.object(manager, "check_telegram_token") as check:
        change(config, {"contrast": 0})

    check.assert_not_called()


# ----------------------------------------------------------------------- secrets


def test_hidden_secret_sent_back_stays(config: ConfigManager) -> None:
    config.set("token", TOKEN)
    assert shown_value(config, "token") == HIDDEN

    assert change(config, {"token": HIDDEN}) == Change()
    assert config.get("token") == TOKEN


def test_webhook_settings(config: ConfigManager) -> None:
    url = "https://ha.local/api/webhook/private-id"
    values = {"webhook_url": url, "webhook_secret": "x", "notify_digest": "20:00"}
    change(config, values)

    assert shown_value(config, "webhook_url") == HIDDEN
    assert shown_value(config, "webhook_secret") == HIDDEN
    assert shown_value(config, "notify_digest") == "20:00"


@pytest.mark.parametrize(
    ("name", "value", "problem"),
    [
        ("webhook_url", "ftp://x", "it must be a web address"),
        ("notify_digest", "8 pm", "it must be a time like 20:00"),
    ],
)
def test_wrong_notification_settings(
    config: ConfigManager, name: str, value: str, problem: str
) -> None:
    with pytest.raises(ChangeError, match=problem):
        change(config, {name: value})


def test_hidden_is_a_value_of_other_entries(config: ConfigManager) -> None:
    assert change(config, {"interval_mult_hotword": HIDDEN}).changed


def test_secret_is_not_in_the_error(config: ConfigManager) -> None:
    with patch(
        "epiframe.bot.telegram.check_token",
        side_effect=OSError(f"url /bot{TOKEN}/getMe"),
    ):
        message = errors(config, {"token": TOKEN})["token"]

    assert message == f"token configuration entry error: url /bot{HIDDEN}/getMe"


def test_empty_secret(config: ConfigManager) -> None:
    config.set("show_weather", "1")
    config.set("apikey", "x")

    message = errors(config, {"apikey": ""})["apikey"]

    assert message == "apikey configuration entry is missing!"
