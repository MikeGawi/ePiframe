import json
import os
import sqlite3
from dataclasses import asdict
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from PIL import Image

from epiframe.config import paths
from epiframe.core import system, wifi
from epiframe.core.releases import Release, State
from epiframe.display.controller import DisplayState, StateFile
from epiframe.mqtt import state as state_module
from epiframe.mqtt.plugins import PluginSensor
from epiframe.mqtt.state import FrameState, photo_count, photo_message, wifi_signal
from epiframe.photos.index import PhotoIndex
from epiframe.plugins.sensors import Sensor
from epiframe.service.frame import Frame
from epiframe.service.health import Health
from epiframe.version import VERSION
from tests.epiframe.service.conftest import MakeFrame


@pytest.fixture(autouse=True)
def readings(monkeypatch: pytest.MonkeyPatch) -> None:
    memory = MagicMock()
    memory.ram.percent = 37
    monkeypatch.setattr(system, "memory", lambda: memory)
    monkeypatch.setattr(system, "temperature", lambda: 48.312)
    monkeypatch.setattr(system, "load_average", lambda: (0.314, 0.2, 0.1))
    monkeypatch.setattr(state_module, "wifi_signal", lambda: -61)


def save_state(state: State) -> None:
    """What the daily release check found."""
    Path(paths.RELEASE_FILE).write_text(json.dumps(asdict(state)))


def save_photo(frame: Frame, changed: float = 1_700_000_000) -> Path:
    path = frame.path("photo_convert_filename")
    Image.new("P", (8, 4)).save(path, "BMP")
    os.utime(path, (changed, changed))
    return path


def test_state(make_mqtt_frame: MakeFrame) -> None:
    frame = make_mqtt_frame(slide_interval="5400", photo_convert_path=".")
    save_photo(frame)
    frame.next_update = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    PhotoIndex(frame.config.get("photo_db_file")).close()
    panel = DisplayState(full_total=120, partial_total=7)
    StateFile(paths.DISPLAY_STATE_FILE).save(panel)

    save_state(State(VERSION, 1.0, Release("v9.0.0", "https://release")))
    Path(paths.UPDATE_STARTED_FILE).write_text("{}")  # the frame started it
    health = Health(online=True, problems={"the photo change failed": "No photos"})

    state = FrameState(frame, lambda: health).read()

    changed = datetime.fromisoformat(state.pop("photo_changed"))
    following = datetime.fromisoformat(state.pop("next_update"))
    assert changed.timestamp() == 1_700_000_000
    assert following == frame.next_update
    assert following.utcoffset() is not None  # Home Assistant needs the zone
    assert state == {
        "state": "Idle",
        "hold": "off",
        "internet": "on",
        "problem": "on",
        "problems": {"the photo change failed": "No photos"},
        "photos": 0,
        "temperature": 48.3,
        "memory": 37,
        "load": 0.31,
        "wifi_signal": -61,
        "update": {
            "installed_version": VERSION.removeprefix("v"),
            "latest_version": "9.0.0",
            "title": "ePiframe",
            "release_url": "https://release",
            "in_progress": True,
        },
        "interval": 90,
        "full_refreshes": 120,
        "partial_refreshes": 7,
    }


def test_nothing_known(
    make_mqtt_frame: MakeFrame, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "memory", lambda: None)
    monkeypatch.setattr(system, "temperature", lambda: None)
    monkeypatch.setattr(system, "load_average", lambda: None)
    monkeypatch.setattr(state_module, "wifi_signal", lambda: None)
    frame = make_mqtt_frame(photo_convert_path=".", check_new_version="0")
    frame.next_update = None
    # found before the check was turned off
    save_state(State(VERSION, 1.0, Release("v9.0.0", "https://release")))
    installed = VERSION.removeprefix("v")

    assert FrameState(frame).read() == {
        "state": "Idle",
        "hold": "off",
        "internet": None,
        "problem": "off",
        "problems": {},
        "next_update": None,
        "photo_changed": None,
        "photos": None,
        "temperature": None,
        "memory": None,
        "load": None,
        "wifi_signal": None,
        "update": {
            "installed_version": installed,
            "latest_version": installed,
            "title": "ePiframe",
            "release_url": "https://github.com/MikeGawi/ePiframe/releases",
            "in_progress": False,
        },
        "interval": 10,
        "full_refreshes": 0,
        "partial_refreshes": 0,
    }


@pytest.mark.parametrize(
    ("power", "expected"), [(True, "on"), (False, "off"), (None, None)]
)
def test_hdmi_display(
    power: bool | None, expected: str | None, make_mqtt_frame: MakeFrame
) -> None:
    frame = make_mqtt_frame(display_type="HDMI")
    hdmi: Any = frame.hdmi
    hdmi.state.return_value = power

    assert FrameState(frame).read()["display"] == expected


def test_system_is_read_once_a_minute(
    make_mqtt_frame: MakeFrame, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [100.0]
    monkeypatch.setattr(state_module, "time", MagicMock(monotonic=lambda: now[0]))
    temperatures = iter([40.0, 41.0, 42.0])
    monkeypatch.setattr(system, "temperature", lambda: next(temperatures))
    state = FrameState(make_mqtt_frame())

    assert state.read()["temperature"] == 40
    now[0] += 59
    assert state.read()["temperature"] == 40
    now[0] += 1
    assert state.read()["temperature"] == 41
    state.forget()
    assert state.read()["temperature"] == 42


@pytest.mark.parametrize(("online", "expected"), [(True, "on"), (False, "off")])
def test_internet(online: bool, expected: str, make_mqtt_frame: MakeFrame) -> None:
    state = FrameState(make_mqtt_frame(), lambda: Health(online=online))

    assert state.read()["internet"] == expected


def test_wifi_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wifi, "interfaces", lambda: ["eth9", "wlan0"])
    levels = {"wlan0": -58}
    monkeypatch.setattr(wifi, "signal_level", levels.get)

    assert wifi_signal() == -58
    monkeypatch.setattr(wifi, "interfaces", list)
    assert wifi_signal() is None


def test_photo_count_of_a_busy_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "photos.db"
    path.touch()
    monkeypatch.setattr(
        state_module, "PhotoIndex", MagicMock(side_effect=sqlite3.OperationalError)
    )

    assert photo_count(path) is None


@pytest.mark.parametrize(("display", "expected"), [("SPI", "PNG"), ("HDMI", "JPEG")])
def test_photo_message(display: str, expected: str, make_mqtt_frame: MakeFrame) -> None:
    frame = make_mqtt_frame(display_type=display, photo_convert_path=".")
    save_photo(frame)

    with Image.open(BytesIO(photo_message(frame))) as photo:
        assert photo.format == expected
        assert photo.size == (8, 4)


def test_sensors_of_plugins(
    make_mqtt_frame: MakeFrame, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [100.0]
    monkeypatch.setattr(state_module, "time", MagicMock(monotonic=lambda: now[0]))
    values = iter([12.5, 13.0])
    pm = PluginSensor("weather", Sensor("pm2_5", "PM2.5", lambda: next(values)))
    state = FrameState(make_mqtt_frame())

    assert "plugin_weather_pm2_5" not in state.read()
    # a new sensor is read at once, then with the others once a minute
    assert state.read([pm])["plugin_weather_pm2_5"] == 12.5
    now[0] += 30
    assert state.read([pm])["plugin_weather_pm2_5"] == 12.5
    now[0] += 30
    assert state.read([pm])["plugin_weather_pm2_5"] == 13.0
