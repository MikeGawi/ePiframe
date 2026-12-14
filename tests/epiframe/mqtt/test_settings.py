from pathlib import Path

import pytest

from epiframe.config.changes import ChangeError
from epiframe.config.secrets import is_secret
from epiframe.mqtt.settings import (
    MqttSettings,
    Topics,
    check_link,
    check_prefix,
    frame_id,
)
from epiframe.web.extensions import Level
from tests.epiframe.service.conftest import MakeFrame


def test_defaults(make_frame: MakeFrame) -> None:
    settings = MqttSettings.from_config(make_frame().config)

    assert settings == MqttSettings(
        enabled=False,
        host="homeassistant.local",
        port=1883,
        user="",
        password="",
        tls=False,
        prefix="homeassistant",
        name="ePiframe",
        level=Level.CONTROL,
        photo=False,
    )
    assert settings.place == ("homeassistant.local", 1883, "homeassistant")


def test_password_is_a_secret(make_frame: MakeFrame) -> None:
    password = "hush"  # noqa: S105 (fake)
    config = make_frame(mqtt_password=password).config

    assert is_secret(config, "mqtt_password")
    assert password not in repr(MqttSettings.from_config(config))


@pytest.mark.parametrize("prefix", ["home/+", "#", "/home", "home/", " home"])
def test_wrong_prefix(prefix: str, make_frame: MakeFrame) -> None:
    with pytest.raises(ValueError, match="it can't have"):
        check_prefix(prefix)
    frame = make_frame(use_mqtt="1")
    with pytest.raises(ChangeError):
        frame.change_settings({"mqtt_discovery_prefix": f"{prefix}+"})


def test_prefix() -> None:
    check_prefix("my/home")


@pytest.mark.parametrize(
    "address",
    ["", "http://homeassistant.local:8123", "https://ha.example.com/lovelace/0"],
)
def test_link(address: str) -> None:
    check_link(address)


@pytest.mark.parametrize(
    "address", ["javascript:alert(1)", "homeassistant.local", "http://", "http://a b"]
)
def test_wrong_link(address: str, make_frame: MakeFrame) -> None:
    with pytest.raises(ValueError, match="web address"):
        check_link(address)
    frame = make_frame(use_mqtt="1")
    with pytest.raises(ChangeError):
        frame.change_settings({"home_assistant_url": address})


def test_frame_id(tmp_path: Path) -> None:
    first, second = tmp_path / "1", tmp_path / "2"
    first.write_text("4f5b1c\n")
    second.write_text("4f5b1d\n")

    assert frame_id(first) == frame_id(first)
    assert frame_id(first) != frame_id(second)
    assert len(frame_id(first)) == 12
    assert "4f5b1c" not in frame_id(first)  # the machine id is private


def test_frame_id_without_a_machine_id(tmp_path: Path) -> None:
    assert frame_id(tmp_path / "none") == frame_id(tmp_path / "none")


def test_topics() -> None:
    topics = Topics("abc", "homeassistant")

    assert topics.state == "epiframe/abc/state"
    assert topics.availability == "epiframe/abc/availability"
    assert topics.photo == "epiframe/abc/photo"
    assert topics.command("next") == "epiframe/abc/command/next"
    assert (
        topics.discovery("button", "next")
        == "homeassistant/button/epiframe_abc/next/config"
    )
