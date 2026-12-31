import json
import logging
import socket
import ssl
import threading
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call

import pytest
from paho.mqtt.client import MQTTMessage
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode
from PIL import Image

from epiframe.mqtt import client as client_module
from epiframe.mqtt.client import QOS, HomeAssistant
from epiframe.mqtt.client import make_client as make_paho
from epiframe.mqtt.settings import MqttSettings, Topics
from epiframe.plugins.sensors import Sensor
from epiframe.service.commands import Command
from epiframe.service.frame import Trigger
from epiframe.web.extensions import Level
from tests.epiframe.mqtt.conftest import BASE, FRAME_ID, MakeClient
from tests.epiframe.service.conftest import MakeFrame, write_config

AVAILABILITY = f"{BASE}/availability"
STATE = f"{BASE}/state"
PHOTO = f"{BASE}/photo"
NEXT = f"homeassistant/button/epiframe_{FRAME_ID}/next/config"
OLD = f"homeassistant/button/epiframe_{FRAME_ID}/old/config"

LOGIN = "hush"
SUCCESS = ReasonCode(PacketTypes.CONNACK, "Success")
REFUSED = ReasonCode(PacketTypes.CONNACK, "Not authorized")
LOST = ReasonCode(PacketTypes.DISCONNECT, "Unspecified error")
CLEAN = ReasonCode(PacketTypes.DISCONNECT, "Normal disconnection")


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


def broker(client: HomeAssistant) -> Any:
    return client.client


def sent(client: HomeAssistant) -> dict[str, Any]:
    """The last message by topic since the last look; all are retained."""
    calls = broker(client).publish.call_args_list
    assert all(entry.args[2] == QOS and entry.kwargs["retain"] for entry in calls)
    messages = {entry.args[0]: entry.args[1] for entry in calls}
    broker(client).publish.reset_mock()
    return messages


def connect(client: HomeAssistant) -> None:
    client.on_connect(None, None, None, SUCCESS, None)


def receive(
    client: HomeAssistant, topic: str, payload: bytes = b"PRESS", retain: bool = False
) -> None:
    message = MQTTMessage(topic=topic.encode())
    message.payload = payload
    message.retain = retain
    client.on_message(None, None, message)


def run_command(
    client: HomeAssistant, name: str, payload: bytes = b"PRESS", retain: bool = False
) -> None:
    receive(client, f"{BASE}/command/{name}", payload, retain)


def change(client: HomeAssistant, **entries: str) -> None:
    write_config(client.frame.config_file, **entries)
    client.frame._config_time = None  # the same second


# ------------------------------------------------------------------ connection


def test_paho_client(make_mqtt_frame: MakeFrame) -> None:
    config = make_mqtt_frame(mqtt_user="frame", mqtt_password=LOGIN).config

    client = make_paho(MqttSettings.from_config(config), Topics("abc", "ha"))

    assert client.username == "frame"
    assert client.password == LOGIN
    assert client.will_topic == "epiframe/abc/availability"
    assert client.will_payload == b"offline"
    assert client._client_id == b"epiframe_abc"
    assert client._ssl_context is None


def test_paho_client_with_tls_without_login(make_mqtt_frame: MakeFrame) -> None:
    config = make_mqtt_frame(mqtt_tls="1").config

    client = make_paho(MqttSettings.from_config(config), Topics("abc", "ha"))

    assert client.username is None
    assert client._ssl_context is not None
    assert client._ssl_context.verify_mode == ssl.CERT_REQUIRED
    assert client._ssl_context.check_hostname


def test_makes_its_client(make_mqtt_frame: MakeFrame) -> None:
    client = HomeAssistant(make_mqtt_frame(), threading.Event())

    assert client.client.on_message == client.on_message


@pytest.fixture
def resolved(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """The name of the broker can be found."""
    getaddrinfo = MagicMock(return_value=[])
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return getaddrinfo


@pytest.mark.usefixtures("resolved")
def test_problems_are_logged_once(
    make_client: MakeClient, caplog: pytest.LogCaptureFixture
) -> None:
    client = make_client()

    client.on_connect_fail(None, None)
    client.on_connect_fail(None, None)
    client.on_connect(None, None, None, REFUSED, None)
    assert not client.connected.is_set()
    connect(client)
    assert client.connected.is_set()
    client.on_disconnect(None, None, None, LOST, None)
    assert not client.connected.is_set()
    client.on_disconnect(None, None, None, LOST, None)  # an attempt that failed
    connect(client)
    client.on_disconnect(None, None, None, CLEAN, None)

    assert caplog.messages == [
        "Home Assistant: can't connect to broker:1883 (trying again)",
        "Home Assistant: the broker refused the connection: Not authorized"
        " (trying again)",
        "Home Assistant: connected to broker:1883",
        "Home Assistant: connection to broker:1883 lost: Unspecified error"
        " (trying again)",
        "Home Assistant: connected to broker:1883",
    ]


def test_a_broker_name_that_cant_be_found(
    make_client: MakeClient, resolved: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    resolved.side_effect = socket.gaierror(socket.EAI_NONAME, "Name not known")
    client = make_client()

    client.on_connect_fail(None, None)
    client.on_connect_fail(None, None)
    resolved.side_effect = None  # found again, the broker is down
    client.on_connect_fail(None, None)

    resolved.assert_called_with("broker", 1883, type=socket.SOCK_STREAM)
    assert caplog.messages == [
        "Home Assistant: can't find broker, use the IP address of the broker in"
        " mqtt_host (trying again)",
        "Home Assistant: can't connect to broker:1883 (trying again)",
    ]


def test_an_ip_address_is_always_found() -> None:
    assert client_module.found("127.0.0.1", 1883)


# ------------------------------------------------------------------- what it sends


def test_nothing_without_a_connection(make_client: MakeClient) -> None:
    client = make_client()

    client.step()

    broker(client).publish.assert_not_called()


def test_first_step(make_client: MakeClient) -> None:
    client = make_client()
    connect(client)

    client.step()

    messages = sent(client)
    assert messages[AVAILABILITY] == "online"
    assert json.loads(messages[NEXT])["name"] == "Next Photo"
    assert json.loads(messages[STATE])["state"] == "Idle"
    assert messages[PHOTO] is None  # removed: not shared (any more)
    assert broker(client).subscribe.call_args_list == [
        call(f"{BASE}/command/+", QOS),
        call(f"homeassistant/+/epiframe_{FRAME_ID}/+/config", QOS),
    ]


def test_only_changes_are_sent(make_client: MakeClient) -> None:
    client = make_client()
    connect(client)
    client.step()
    sent(client)

    client.step()
    assert sent(client) == {}

    client.frame.config.set("interval_mult", "0")
    client.step()
    assert sent(client) == {NEXT.replace("next", "longer"): None}


def test_everything_again_after_a_new_connection(make_client: MakeClient) -> None:
    client = make_client()
    connect(client)
    client.step()
    first = sent(client)

    connect(client)
    client.step()

    assert sent(client).keys() == first.keys()


def test_photo(make_client: MakeClient, monkeypatch: pytest.MonkeyPatch) -> None:
    client = make_client(mqtt_photo="1", photo_convert_path=".")
    connect(client)
    client.step()
    assert PHOTO not in sent(client)  # no photo yet

    Image.new("P", (8, 4)).save(client.frame.path("photo_convert_filename"), "BMP")
    busy = MagicMock(return_value=True)
    monkeypatch.setattr(type(client.frame), "busy", property(busy))
    client.step()
    assert PHOTO not in sent(client)  # the display doesn't show it yet

    busy.return_value = False
    client.step()
    assert sent(client)[PHOTO].startswith(b"\x89PNG")
    client.step()
    assert PHOTO not in sent(client)


def test_broken_photo(
    make_client: MakeClient, caplog: pytest.LogCaptureFixture
) -> None:
    client = make_client(mqtt_photo="1", photo_convert_path=".")
    client.frame.path("photo_convert_filename").write_text("no photo")
    connect(client)

    client.step()
    client.step()

    assert PHOTO not in sent(client)
    assert caplog.text.count("Home Assistant: can't send the photo") == 1


def test_entities_of_a_previous_run_are_removed(make_client: MakeClient) -> None:
    client = make_client()
    connect(client)
    client.step()
    sent(client)

    receive(client, OLD, b"{}", retain=True)
    receive(client, NEXT, b"{}", retain=True)  # still there
    receive(client, OLD, b"")  # the removal itself

    assert sent(client) == {OLD: None}


# ------------------------------------------------------------------ commands


def ready(make_client: MakeClient, **entries: str) -> HomeAssistant:
    client = make_client(**entries)
    connect(client)
    client.step()
    return client


def test_command(
    make_client: MakeClient,
    triggers: list[Trigger],
    caplog: pytest.LogCaptureFixture,
) -> None:
    run_command(ready(make_client), "next")

    assert triggers == [Trigger.NEXT_PHOTO]
    assert "Home Assistant (MQTT): command next" in caplog.messages


def test_command_with_an_argument(make_client: MakeClient) -> None:
    client = ready(make_client, display_type="HDMI")
    hdmi: Any = client.frame.hdmi

    run_command(client, "display", b"off")
    hdmi.state.return_value = False
    client.step()

    hdmi.set.assert_called_once_with(False)
    assert json.loads(sent(client)[STATE])["display"] == "off"  # right away


def test_interval(make_client: MakeClient) -> None:
    client = ready(make_client, mqtt_level="admin")

    run_command(client, "interval", b"25m")

    assert client.frame.slide_interval == 1500


@pytest.mark.parametrize(
    ("name", "payload", "retain", "message"),
    [
        ("next", b"PRESS", True, "command 'next' ignored: retained"),
        ("reboot", b"PRESS", False, "command 'reboot' ignored: not allowed or unknown"),
        ("nothing", b"x", False, "command 'nothing' ignored: not allowed or unknown"),
        ("display", b"maybe", False, "display refused: Wrong power 'maybe'"),
        ("next", b"", False, ""),
    ],
)
def test_commands_not_run(
    name: str,
    payload: bytes,
    retain: bool,
    message: str,
    *,
    make_client: MakeClient,
    triggers: list[Trigger],
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = ready(make_client, display_type="HDMI")
    hdmi: Any = client.frame.hdmi

    run_command(client, name, payload, retain)

    assert triggers == []
    hdmi.set.assert_not_called()
    assert message in caplog.text


def test_long_argument_is_cut(make_client: MakeClient) -> None:
    client = ready(make_client)
    run = MagicMock()
    client.commands["longer"] = Command(
        "longer",
        "",
        Level.CONTROL,
        run,
        argument=client.commands["longer"].argument,
    )

    run_command(client, "longer", b"1\n2 " + b"3" * 2100)

    run.assert_called_once_with("1 2 " + "3" * 1996)


def test_error_of_a_command(
    make_client: MakeClient, caplog: pytest.LogCaptureFixture
) -> None:
    client = ready(make_client)
    client.commands["next"] = Command(
        "next", "", Level.CONTROL, MagicMock(side_effect=RuntimeError("bug"))
    )

    run_command(client, "next")

    assert f"error handling {BASE}/command/next: bug" in caplog.text


# --------------------------------------------------------------- run and stop


def test_run_until_the_stop(
    make_client: MakeClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client()
    monkeypatch.setattr(client_module, "POLL", 0)
    broker(client).loop_start.side_effect = lambda: connect(client)
    steps: list[None] = []

    def step() -> None:
        steps.append(None)
        if len(steps) == 2:
            client.stopping.set()

    monkeypatch.setattr(client, "step", step)
    client.run()

    assert len(steps) == 2
    broker(client).connect_async.assert_called_once_with("broker", 1883, 60)
    assert sent(client) == {AVAILABILITY: "offline"}
    broker(client).disconnect.assert_called_once_with()
    broker(client).loop_stop.assert_called_once_with()


def test_stop_without_a_connection(make_client: MakeClient) -> None:
    client = make_client()
    client.stopping.set()

    client.run()

    broker(client).publish.assert_not_called()
    broker(client).disconnect.assert_called_once_with()


@pytest.mark.parametrize(
    ("entries", "gone"),
    [
        ({"use_mqtt": "0"}, True),
        ({"mqtt_host": "other"}, True),
        ({"mqtt_discovery_prefix": "ha"}, True),
        ({"mqtt_level": "viewer"}, False),
    ],
)
def test_changed_settings_end_the_run(
    entries: dict[str, str], gone: bool, make_client: MakeClient
) -> None:
    client = ready(make_client)
    sent(client)

    change(client, **({"use_mqtt": "1", "mqtt_host": "broker"} | entries))
    client.run()

    messages = sent(client)
    if gone:
        assert set(messages.values()) == {None}
        assert messages.keys() >= {NEXT, STATE, PHOTO, AVAILABILITY}
    else:
        assert messages == {AVAILABILITY: "offline"}


def test_unsaved_settings_are_no_change(make_client: MakeClient) -> None:
    client = make_client()

    client.frame.config.set("mqtt_host", "half")

    assert not client.changed()
    assert Path(client.frame.config_file).exists()


def test_sensors_of_plugins(make_client: MakeClient) -> None:
    client = make_client()
    weather = MagicMock(folder="weather")
    weather.sensors.return_value = [Sensor("pm2_5", "Outdoor PM2.5", lambda: 12.5)]
    plugins: Any = client.frame.plugins
    plugins.with_hook.return_value = [weather]
    topic = f"homeassistant/sensor/epiframe_{FRAME_ID}/plugin_weather_pm2_5/config"
    connect(client)

    client.step()
    messages = sent(client)
    assert json.loads(messages[topic])["name"] == "Outdoor PM2.5"
    assert json.loads(messages[STATE])["plugin_weather_pm2_5"] == 12.5

    plugins.with_hook.return_value = []  # the plugin is disabled
    client.step()
    assert sent(client)[topic] is None
