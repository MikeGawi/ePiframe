"""The entities of the frame in Home Assistant (MQTT discovery).

:func:`announcements` makes one retained message per entity: sensors that read
the state message (:mod:`epiframe.mqtt.state`), binary sensors of the internet
connection and of the problems, an update entity of the releases, a button for
every command with a WebUI button that ``mqtt_level`` allows (also those of
plugins), switches for the hold and an HDMI display, the interval, a text for
the message on the frame, the displayed photo (``mqtt_photo``) and the sensors of
the enabled plugins (:mod:`epiframe.mqtt.plugins`). The image
from an address has no entity: an automation sends its address to the command
topic of ``image``.
"""

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from epiframe.config.property import ValueSource
from epiframe.display.options import DisplayType
from epiframe.mqtt.plugins import KEY, PluginSensor
from epiframe.mqtt.settings import MqttSettings, Topics
from epiframe.service.commands import Command, Commands
from epiframe.service.frame import BUSY, IDLE
from epiframe.version import VERSION

ONLINE, OFFLINE = "online", "offline"
ON, OFF = "on", "off"
# commands that aren't buttons; also the names of their state values
DISPLAY = "display"
INTERVAL = "interval"
HOLD = "hold"
RESUME = "resume"  # the hold switch does it
MESSAGE = "message"  # a text entity
IMAGE = "image"  # no entity: the command topic only
UPDATE = "update"  # the install of the update entity (mqtt_level admin)
INSTALL = "install"
MESSAGE_LIMIT = 255  # characters of the text entity (Home Assistant's most)
LONGEST_INTERVAL = 7 * 24 * 60  # minutes; the shortest one is SHORTEST_INTERVAL
SHORTEST_INTERVAL = 3
SITE = "https://github.com/MikeGawi/ePiframe"
# the argument a button sends for a command that takes one
ARGUMENTS = {"longer": "2"}
NAMES = {"longer": "Show Longer \N{MULTIPLICATION SIGN}2"}
ICONS = {
    "next": "mdi:skip-next",
    "previous": "mdi:skip-previous",
    "longer": "mdi:timer-sand",
    "poweroff": "mdi:power",
    "clean": "mdi:broom",
    "storage": "mdi:package-variant",
}
SWITCHES = {
    DISPLAY: ("Display", "mdi:monitor"),
    HOLD: ("Hold Photo", "mdi:pause-circle"),
}
RESTARTS = ("restart", "reboot")
PNG, JPEG = "PNG", "JPEG"

Payload = dict[str, Any]


@dataclass(frozen=True)
class Sensor:
    """A sensor with the value ``key`` of the state message."""

    key: str
    name: str
    more: Payload


SENSORS = (
    Sensor(
        "state",
        "State",
        {"device_class": "enum", "options": [IDLE, BUSY], "icon": "mdi:image-frame"},
    ),
    Sensor("next_update", "Next photo", {"device_class": "timestamp"}),
    Sensor("photo_changed", "Photo changed", {"device_class": "timestamp"}),
    Sensor(
        "photos",
        "Photos",
        {"state_class": "measurement", "icon": "mdi:image-multiple"},
    ),
    Sensor(
        "temperature",
        "CPU temperature",
        {
            "device_class": "temperature",
            "unit_of_measurement": "\N{DEGREE SIGN}C",
            "state_class": "measurement",
            "entity_category": "diagnostic",
        },
    ),
    Sensor(
        "memory",
        "Used memory",
        {
            "unit_of_measurement": "%",
            "state_class": "measurement",
            "icon": "mdi:memory",
            "entity_category": "diagnostic",
        },
    ),
    Sensor(
        "load",
        "Load",
        {
            "state_class": "measurement",
            "icon": "mdi:gauge",
            "entity_category": "diagnostic",
        },
    ),
    Sensor(
        "wifi_signal",
        "Wi-Fi signal",
        {
            "device_class": "signal_strength",
            "unit_of_measurement": "dBm",
            "state_class": "measurement",
            "entity_category": "diagnostic",
        },
    ),
)

# binary sensors for automations: ``on`` = connected / a problem goes on
BINARY_SENSORS = (
    Sensor(
        "internet",
        "Internet",
        {"device_class": "connectivity", "entity_category": "diagnostic"},
    ),
    Sensor("problem", "Problem", {"device_class": "problem"}),
)


PANEL_SENSORS = (
    Sensor(
        "full_refreshes",
        "Full panel refreshes",
        {
            "state_class": "total_increasing",
            "icon": "mdi:counter",
            "entity_category": "diagnostic",
        },
    ),
    Sensor(
        "partial_refreshes",
        "Partial panel refreshes",
        {
            "state_class": "total_increasing",
            "icon": "mdi:counter",
            "entity_category": "diagnostic",
        },
    ),
)


def is_hdmi(config: ValueSource) -> bool:
    return DisplayType.is_hdmi(config.get("display_type"))


def photo_format(config: ValueSource) -> str:
    """The format of the photo message: exact for e-Paper (few colors), small for
    the full colors of an HDMI display."""
    return JPEG if is_hdmi(config) else PNG


def _usable(command: Command, config: ValueSource) -> bool:
    return command.available() and _wanted(command, config)


def _wanted(command: Command, config: ValueSource) -> bool:
    if command.name == DISPLAY:
        return is_hdmi(config)
    if command.name == "longer":  # refused when it is off
        return bool(config.getint("interval_mult"))
    if command.name in {INTERVAL, RESUME, MESSAGE, IMAGE}:
        return command.name != RESUME  # the hold switch resumes
    return command.button is not None and KEY.fullmatch(command.name) is not None


def offered(
    commands: Commands, settings: MqttSettings, config: ValueSource
) -> dict[str, Command]:
    """The commands Home Assistant may run, by name."""
    allowed: Iterable[Command] = (c for c in commands if c.level <= settings.level)
    return {c.name: c for c in allowed if _usable(c, config)}


def _button(command: Command, topics: Topics) -> Payload:
    label = command.button.label if command.button else command.name
    payload: Payload = {
        "name": NAMES.get(command.name, label),
        "command_topic": topics.command(command.name),
        "payload_press": ARGUMENTS.get(command.name, "PRESS"),
    }
    if command.name in RESTARTS:
        payload["device_class"] = "restart"
    if command.name in ICONS:
        payload["icon"] = ICONS[command.name]
    return payload


def _value(key: str, filters: str = "") -> str:
    """The template of a value of the state: by its key, as ``value_json.update``
    would be the method of the dictionary (Home Assistant fails then)."""
    return f"{{{{ value_json['{key}']{filters} }}}}"


def _switch(command: str, topics: Topics) -> Payload:
    name, icon = SWITCHES[command]
    return {
        "name": name,
        "icon": icon,
        "command_topic": topics.command(command),
        "payload_on": ON,
        "payload_off": OFF,
        "state_topic": topics.state,
        "value_template": _value(command),
    }


def _number(topics: Topics) -> Payload:
    return {
        "name": "Interval",
        "icon": "mdi:timer-outline",
        "command_topic": topics.command(INTERVAL),
        "command_template": "{{ value | int }}m",
        "state_topic": topics.state,
        "value_template": _value(INTERVAL),
        "unit_of_measurement": "min",
        "min": SHORTEST_INTERVAL,
        "max": LONGEST_INTERVAL,
        "step": 1,
        "mode": "box",
        "entity_category": "config",
    }


def sensors(config: ValueSource) -> tuple[Sensor, ...]:
    """The sensors of this frame (the panel ones: e-Paper only)."""
    return SENSORS if is_hdmi(config) else SENSORS + PANEL_SENSORS


def _control(command: Command, topics: Topics) -> tuple[str, Payload]:
    """The platform and the payload of the entity that runs ``command``."""
    if command.name in SWITCHES:
        return "switch", _switch(command.name, topics)
    if command.name == INTERVAL:
        return "number", _number(topics)
    if command.name == MESSAGE:
        return "text", _text(topics)
    return "button", _button(command, topics)


def _text(topics: Topics) -> Payload:
    """The message: what is typed in is shown (``30m`` first: for that time)."""
    return {
        "name": "Message",
        "command_topic": topics.command(MESSAGE),
        "max": MESSAGE_LIMIT,
        "icon": "mdi:message-text",
    }


def _sensor(sensor: Sensor, topics: Topics) -> Payload:
    return {
        "name": sensor.name,
        "state_topic": topics.state,
        "value_template": _value(sensor.key),
        **sensor.more,
    }


def _binary_sensor(sensor: Sensor, topics: Topics) -> Payload:
    payload = {**_sensor(sensor, topics), "payload_on": ON, "payload_off": OFF}
    if sensor.key == "problem":  # what failed, with the reason
        payload["json_attributes_topic"] = topics.state
        payload["json_attributes_template"] = _value("problems", " | tojson")
    return payload


def _update(topics: Topics, install: bool) -> Payload:
    """The releases; ``install``: Home Assistant may start the update (the
    ``update`` command is offered, level admin)."""
    payload: Payload = {
        "name": "Software",
        "state_topic": topics.state,
        "value_template": _value("update", " | tojson"),
        "entity_category": "diagnostic",
    }
    if install:
        payload |= {"command_topic": topics.command(UPDATE), "payload_install": INSTALL}
    return payload


def _photo(topics: Topics, config: ValueSource) -> Payload:
    return {
        "name": "Photo",
        "image_topic": topics.photo,
        "content_type": f"image/{photo_format(config).lower()}",
    }


def _plugin_sensor(sensor: PluginSensor, topics: Topics) -> Payload:
    return {
        "state_topic": topics.state,
        "value_template": _value(sensor.key),
        **sensor.payload(),
    }


def _offers(commands: Iterable[Command], name: str) -> bool:
    return any(command.name == name for command in commands)


def _with_entity(commands: Iterable[Command]) -> list[Command]:
    return [command for command in commands if command.name not in {IMAGE, UPDATE}]


def _sensors(
    topics: Topics, config: ValueSource, plugin_sensors: Iterable[PluginSensor]
) -> Iterator[tuple[str, str, Payload]]:
    for sensor in sensors(config):
        yield "sensor", sensor.key, _sensor(sensor, topics)
    for plugin_sensor in plugin_sensors:
        yield "sensor", plugin_sensor.key, _plugin_sensor(plugin_sensor, topics)


def _entities(
    commands: Iterable[Command],
    settings: MqttSettings,
    topics: Topics,
    config: ValueSource,
    plugin_sensors: Iterable[PluginSensor],
) -> Iterator[tuple[str, str, Payload]]:
    """The ``(platform, key, payload)`` of every entity."""
    yield from _sensors(topics, config, plugin_sensors)
    for sensor in BINARY_SENSORS:
        yield "binary_sensor", sensor.key, _binary_sensor(sensor, topics)
    commands = list(commands)
    yield "update", "update", _update(topics, _offers(commands, UPDATE))
    for command in _with_entity(commands):
        platform, payload = _control(command, topics)
        yield platform, command.name, payload
    if settings.photo:
        yield "image", "photo", _photo(topics, config)


def announcements(
    commands: Iterable[Command],
    settings: MqttSettings,
    topics: Topics,
    config: ValueSource,
    plugin_sensors: Iterable[PluginSensor] = (),
) -> dict[str, str]:
    """The discovery messages (JSON) by their topics."""
    common = {
        "availability_topic": topics.availability,
        "device": {
            "identifiers": [topics.node],
            "name": settings.name,
            "manufacturer": "ePiframe",
            "model": f"Photo frame ({config.get('display_type')})",
            "sw_version": VERSION,
        },
        "origin": {"name": "ePiframe", "sw_version": VERSION, "support_url": SITE},
    }
    return {
        topics.discovery(platform, key): json.dumps(
            {"unique_id": f"{topics.node}_{key}", **payload, **common}
        )
        for platform, key, payload in _entities(
            commands, settings, topics, config, plugin_sensors
        )
    }
