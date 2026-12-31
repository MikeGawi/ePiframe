import json
from collections import defaultdict
from typing import Any
from unittest.mock import patch

import pytest
from jinja2 import StrictUndefined
from jinja2.sandbox import ImmutableSandboxedEnvironment

from epiframe.mqtt.entities import announcements, offered
from epiframe.mqtt.plugins import PluginSensor
from epiframe.mqtt.settings import MqttSettings, Topics
from epiframe.plugins.sensors import Sensor
from epiframe.service.commands import Button, Command, Commands
from epiframe.service.frame import Frame
from epiframe.version import VERSION
from epiframe.web.extensions import Level
from tests.epiframe.service.conftest import MakeFrame

TOPICS = Topics("abc", "homeassistant")
SENSORS = [
    "sensor/state",
    "sensor/next_update",
    "sensor/photo_changed",
    "sensor/photos",
    "sensor/temperature",
    "sensor/memory",
    "sensor/load",
    "sensor/wifi_signal",
]
PANEL = ["sensor/full_refreshes", "sensor/partial_refreshes"]
HEALTH = ["binary_sensor/internet", "binary_sensor/problem", "update/update"]


def entities(frame: Frame) -> dict[str, dict[str, Any]]:
    """The payloads by ``platform/key``."""
    settings = MqttSettings.from_config(frame.config)
    commands = offered(frame.commands, settings, frame.config).values()
    messages = announcements(commands, settings, TOPICS, frame.config)
    return {
        topic.removeprefix("homeassistant/")
        .removesuffix("/config")
        .replace("epiframe_abc/", ""): json.loads(payload)
        for topic, payload in messages.items()
    }


def names(commands: Commands, frame: Frame) -> list[str]:
    settings = MqttSettings.from_config(frame.config)
    return list(offered(commands, settings, frame.config))


def test_viewer_sees_only_the_sensors(make_mqtt_frame: MakeFrame) -> None:
    assert list(entities(make_mqtt_frame(mqtt_level="viewer"))) == [
        *SENSORS,
        *PANEL,
        *HEALTH,
    ]


def test_control(make_mqtt_frame: MakeFrame) -> None:
    assert list(entities(make_mqtt_frame())) == [
        *SENSORS,
        *PANEL,
        *HEALTH,
        "button/next",
        "button/previous",
        "button/longer",
        "switch/hold",
        "text/message",
        "button/clean",
    ]


def test_admin_with_hdmi_and_the_photo(make_mqtt_frame: MakeFrame) -> None:
    frame = make_mqtt_frame(mqtt_level="admin", display_type="HDMI", mqtt_photo="1")

    assert list(entities(frame)) == [
        *SENSORS,
        *HEALTH,
        "button/next",
        "button/previous",
        "button/longer",
        "switch/hold",
        "text/message",
        "switch/display",
        "button/restart",
        "button/reboot",
        "button/poweroff",
        "number/interval",
        "image/photo",
    ]


def test_longer_only_when_it_is_on(make_mqtt_frame: MakeFrame) -> None:
    assert "button/longer" not in entities(make_mqtt_frame(interval_mult="0"))


def test_device_and_availability_of_every_entity(make_mqtt_frame: MakeFrame) -> None:
    payloads = entities(make_mqtt_frame(mqtt_level="admin", mqtt_name="Kitchen"))

    for payload in payloads.values():
        assert payload["availability_topic"] == "epiframe/abc/availability"
        assert payload["device"] == {
            "identifiers": ["epiframe_abc"],
            "name": "Kitchen",
            "manufacturer": "ePiframe",
            "model": "Photo frame (SPI)",
            "sw_version": VERSION,
        }
        assert payload["origin"]["name"] == "ePiframe"
    ids = [payload["unique_id"] for payload in payloads.values()]
    assert len(set(ids)) == len(ids)


def test_payloads(make_mqtt_frame: MakeFrame) -> None:
    payloads = entities(
        make_mqtt_frame(mqtt_level="admin", display_type="HDMI", mqtt_photo="1")
    )

    def has(key: str, **expected: object) -> None:
        assert payloads[key].items() >= expected.items()

    has(
        "sensor/temperature",
        unique_id="epiframe_abc_temperature",
        state_topic="epiframe/abc/state",
        value_template="{{ value_json['temperature'] }}",
        unit_of_measurement="°C",
    )
    has(
        "button/longer",
        name="Show Longer \N{MULTIPLICATION SIGN}2",
        command_topic="epiframe/abc/command/longer",
        payload_press="2",
    )
    has("button/next", name="Next Photo", payload_press="PRESS")
    has("button/reboot", device_class="restart")
    has(
        "switch/display",
        payload_on="on",
        payload_off="off",
        value_template="{{ value_json['display'] }}",
    )
    has("switch/hold", name="Hold Photo", command_topic="epiframe/abc/command/hold")
    has("number/interval", command_template="{{ value | int }}m", min=3)
    has("image/photo", image_topic="epiframe/abc/photo", content_type="image/jpeg")
    has("sensor/wifi_signal", device_class="signal_strength", unit_of_measurement="dBm")
    has(
        "binary_sensor/internet",
        device_class="connectivity",
        payload_on="on",
        value_template="{{ value_json['internet'] }}",
    )
    has(
        "binary_sensor/problem",
        device_class="problem",
        json_attributes_topic="epiframe/abc/state",
        json_attributes_template="{{ value_json['problems'] | tojson }}",
    )
    assert "json_attributes_topic" not in payloads["binary_sensor/internet"]
    has(
        "update/update",
        state_topic="epiframe/abc/state",
        value_template="{{ value_json['update'] | tojson }}",
    )
    assert "command_topic" not in payloads["update/update"]  # no update unit


@pytest.mark.parametrize(("level", "install"), [("admin", True), ("control", False)])
def test_install_from_home_assistant(
    make_mqtt_frame: MakeFrame, level: str, install: bool
) -> None:
    with patch("epiframe.core.updater.installed", return_value=True):
        payloads = entities(make_mqtt_frame(mqtt_level=level))

    update = payloads["update/update"]
    assert ("button/update" in payloads) is False  # the install of the entity
    assert (update.get("command_topic") == "epiframe/abc/command/update") is install
    assert (update.get("payload_install") == "install") is install


def test_templates_render_in_home_assistant(make_mqtt_frame: MakeFrame) -> None:
    """Rendered as Home Assistant does (a sandbox): ``value_json.update`` would
    be the method of the dictionary, which the sandbox refuses."""
    environment = ImmutableSandboxedEnvironment(undefined=StrictUndefined)
    payloads = entities(make_mqtt_frame(mqtt_level="admin", mqtt_photo="1"))
    templates = [
        template
        for payload in payloads.values()
        for name in ("value_template", "json_attributes_template")
        if (template := payload.get(name))
    ]
    # every key a value of its own, the update and the problems a dictionary
    state: dict[str, Any] = defaultdict(str)
    state |= {"update": {"latest_version": "9.0.0"}, "problems": {"a": "b"}}

    rendered = [
        environment.from_string(text).render(value_json=state) for text in templates
    ]

    assert '{"latest_version": "9.0.0"}' in rendered
    assert '{"a": "b"}' in rendered


def test_photo_of_an_e_paper_display(make_mqtt_frame: MakeFrame) -> None:
    payload = entities(make_mqtt_frame(mqtt_photo="1"))["image/photo"]

    assert payload["content_type"] == "image/png"


@pytest.mark.parametrize(
    ("name", "button", "expected"),
    [
        ("lamp", Button("Lamp", "bi bi-lightbulb"), ["lamp"]),
        ("lamp", None, []),  # nothing to show
        ("my/lamp +", Button("Lamp", "bi bi-lightbulb"), []),  # not for a topic
    ],
)
def test_commands_of_plugins(
    name: str, button: Button | None, expected: list[str], make_mqtt_frame: MakeFrame
) -> None:
    command = Command(name, "", Level.CONTROL, lambda _: "OK", button=button)

    assert names(Commands([command]), make_mqtt_frame()) == expected


def test_message_and_image(make_mqtt_frame: MakeFrame) -> None:
    frame = make_mqtt_frame()

    assert entities(frame)["text/message"] | {"device": None, "origin": None} == {
        "unique_id": "epiframe_abc_message",
        "name": "Message",
        "command_topic": "epiframe/abc/command/message",
        "max": 255,
        "icon": "mdi:message-text",
        "availability_topic": "epiframe/abc/availability",
        "device": None,
        "origin": None,
    }
    # an automation sends the address of the image: no entity
    assert "image" in names(frame.commands, frame)
    assert not [key for key in entities(frame) if key.endswith("/image")]


def test_sensors_of_plugins(make_mqtt_frame: MakeFrame) -> None:
    frame = make_mqtt_frame()
    settings = MqttSettings.from_config(frame.config)
    pm = Sensor("pm2_5", "Outdoor PM2.5", lambda: 1, unit="µg/m³")

    messages = announcements(
        [], settings, TOPICS, frame.config, [PluginSensor("weather", pm)]
    )

    payload = json.loads(
        messages["homeassistant/sensor/epiframe_abc/plugin_weather_pm2_5/config"]
    )
    assert payload["unique_id"] == "epiframe_abc_plugin_weather_pm2_5"
    assert payload["name"] == "Outdoor PM2.5"
    assert payload["unit_of_measurement"] == "µg/m³"
    assert payload["value_template"] == "{{ value_json['plugin_weather_pm2_5'] }}"
    assert payload["state_topic"] == TOPICS.state
    assert payload["device"]["name"] == settings.name
