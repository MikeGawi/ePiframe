"""The MQTT client of the frame for Home Assistant (a thread of the service).

It announces the entities (:mod:`epiframe.mqtt.entities`), publishes the state
when it changes and runs the commands that come back, like the other surfaces:
through the command registry, with the level of ``mqtt_level`` and a log line.

- All messages of the frame are retained: Home Assistant knows the frame after its
  own restart. The broker marks the frame unavailable when it disappears.
- An empty message is ignored: it removes a retained one, it is no command.
- A retained command is ignored: the broker would repeat it at every connection,
  a retained ``reboot`` would reboot the frame over and over.
- An entity that isn't announced any more (a removed plugin, a lower level) is
  removed from Home Assistant; all of them when ``use_mqtt`` is turned off.
- The connection is opened again by itself; a problem is logged once. A broker
  name that can't be found (a ``.local`` name may stop answering) has its own
  message: the IP address of the broker works then.

Changed settings end :meth:`HomeAssistant.run`: the service starts it again.
"""

import json
import socket
import ssl
import threading
from collections.abc import Sequence
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

from epiframe.core.logs import get_logger
from epiframe.mqtt.entities import OFFLINE, ONLINE, announcements, offered
from epiframe.mqtt.plugins import PluginSensor
from epiframe.mqtt.settings import MqttSettings, Topics, frame_id
from epiframe.mqtt.state import PHOTO, FrameState, State, photo_message
from epiframe.service.commands import Command, Refused, run_by
from epiframe.service.frame import Frame
from epiframe.service.health import Health, HealthSource

WHO = "Home Assistant (MQTT)"
POLL = 2  # seconds between two looks at the state of the frame
KEEPALIVE = 60
RECONNECT_MAX = 120  # seconds between two attempts to connect, at most
STOP_WAIT = 2  # seconds for the last message
ARGUMENT_LIMIT = 2000  # characters: an address of an image may be long
QOS = 1  # delivered at least once

log = get_logger("mqtt")


def make_client(settings: MqttSettings, topics: Topics) -> mqtt.Client:
    """The client for the broker of ``settings``, not connected yet."""
    client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id=topics.node)
    if settings.user:
        client.username_pw_set(settings.user, settings.password or None)
    if settings.tls:
        client.tls_set_context(ssl.create_default_context())
    client.will_set(topics.availability, OFFLINE, QOS, retain=True)
    client.reconnect_delay_set(max_delay=RECONNECT_MAX)
    return client


def found(host: str, port: int) -> bool:
    """Whether the name of the broker can be found (an IP address always)."""
    try:
        socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False
    return True


def _argument(command: Command, payload: bytes | bytearray) -> str:
    """The argument in a message (a button of a command without one sends text
    too): one line."""
    if command.argument is None:
        return ""
    return " ".join(payload.decode(errors="replace").split())[:ARGUMENT_LIMIT]


class HomeAssistant:
    """The frame in Home Assistant; :meth:`run` blocks until the service stops
    or the settings change."""

    def __init__(
        self,
        frame: Frame,
        stopping: threading.Event,
        client: mqtt.Client | None = None,
        health: HealthSource = Health,
    ) -> None:
        self.frame = frame
        self.stopping = stopping
        self.settings = MqttSettings.from_config(frame.config)
        self.topics = Topics(frame_id(), self.settings.prefix)
        self.client = client or make_client(self.settings, self.topics)
        self.client.on_connect = self.on_connect
        self.client.on_connect_fail = self.on_connect_fail
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        self.state = FrameState(frame, health)
        self.commands: dict[str, Command] = {}
        self.connected = threading.Event()
        self._new_connection = threading.Event()  # nothing sent over it yet
        self._announced: dict[str, str] = {}
        self._sent_state: State = {}
        self._sent_photo = 0.0  # its modification time
        self._problem = ""

    # ------------------------------------------------------ the service's thread

    def run(self) -> None:
        settings = self.settings
        self.client.connect_async(settings.host, settings.port, KEEPALIVE)
        self.client.loop_start()
        try:
            while not self.stopping.is_set() and not self.changed():
                self.step()
                self.stopping.wait(POLL)
        finally:
            self.close()

    def changed(self) -> bool:
        """Whether the saved settings are others now."""
        self.frame.refresh()
        config = self.frame.config
        # the WebUI may have half of a change
        return not config.unsaved and MqttSettings.from_config(config) != self.settings

    def step(self) -> None:
        """Send what changed since the last time."""
        if not self.connected.is_set():
            return
        config = self.frame.config
        self.commands = offered(self.frame.commands, self.settings, config)
        plugin_sensors = self.state.plugin_sensors.current()
        if self._new_connection.is_set():
            self._new_connection.clear()
            self._start_over()
        self.announce(
            announcements(
                self.commands.values(),
                self.settings,
                self.topics,
                config,
                plugin_sensors,
            )
        )
        self.publish_state(plugin_sensors)
        if self.settings.photo:
            self.publish_photo()

    def _start_over(self) -> None:
        """A new connection: the broker may have lost everything."""
        self._announced, self._sent_state, self._sent_photo = {}, {}, 0.0
        if not self.settings.photo:
            self._publish(self.topics.photo, None)  # shared before
        self.client.subscribe(self.topics.command("+"), QOS)
        self._publish(self.topics.availability, ONLINE)

    def announce(self, wanted: dict[str, str]) -> None:
        """Announce the new entities, remove those that are gone."""
        before, self._announced = self._announced, wanted
        for topic in before.keys() - wanted.keys():
            self._publish(topic, None)
        for topic, payload in wanted.items() - before.items():
            self._publish(topic, payload)
        if not before:  # what a previous run announced: see on_message
            self.client.subscribe(self.topics.discovery("+", "+"), QOS)

    def publish_state(self, plugin_sensors: Sequence[PluginSensor] = ()) -> None:
        state = self.state.read(plugin_sensors)
        if state != self._sent_state:
            self._publish(self.topics.state, json.dumps(state))
            self._sent_state = state

    def publish_photo(self) -> None:
        """Send the displayed photo once it is complete (not during a change)."""
        changed = self.frame.modified(PHOTO)
        if not changed or changed == self._sent_photo or self.frame.busy:
            return
        self._sent_photo = changed
        try:
            self._publish(self.topics.photo, photo_message(self.frame))
        except OSError as error:
            log.error(f"Home Assistant: can't send the photo: {error}")

    def _publish(self, topic: str, payload: str | bytes | None) -> mqtt.MQTTMessageInfo:
        """Send a retained message (``None``: remove it from the broker)."""
        return self.client.publish(topic, payload, QOS, retain=True)

    def close(self) -> None:
        """Say goodbye: the broker doesn't announce a clean disconnection."""
        if self.connected.is_set():
            moved = self.moved()
            if moved:
                self.withdraw()
            last = self._publish(self.topics.availability, None if moved else OFFLINE)
            last.wait_for_publish(STOP_WAIT)
        self.client.disconnect()
        self.client.loop_stop()

    def moved(self) -> bool:
        """Whether the frame leaves this broker: turned off, or another one."""
        if self.stopping.is_set():
            return False
        now = MqttSettings.from_config(self.frame.config)
        return not now.enabled or now.place != self.settings.place

    def withdraw(self) -> None:
        """Remove the frame from Home Assistant."""
        for topic in (*self._announced, self.topics.state, self.topics.photo):
            self._publish(topic, None)

    # ----------------------------------------------------------- paho's thread

    def on_connect(
        self, _client: Any, _data: Any, _flags: Any, reason: Any, _properties: Any
    ) -> None:
        if reason.is_failure:
            self._failed(f"the broker refused the connection: {reason}")
            return
        log.info(f"Home Assistant: connected to {self._broker}")
        self._problem = ""
        self._new_connection.set()
        self.connected.set()

    def on_connect_fail(self, _client: Any, _data: Any) -> None:
        host = self.settings.host
        if found(host, self.settings.port):
            self._failed(f"can't connect to {self._broker}")
        else:
            self._failed(
                f"can't find {host}, use the IP address of the broker in mqtt_host"
            )

    def on_disconnect(
        self, _client: Any, _data: Any, _flags: Any, reason: Any, _properties: Any
    ) -> None:
        was_connected = self.connected.is_set()
        self.connected.clear()
        if was_connected and reason.is_failure:
            self._failed(f"connection to {self._broker} lost: {reason}")

    @property
    def _broker(self) -> str:
        return f"{self.settings.host}:{self.settings.port}"

    def _failed(self, problem: str) -> None:
        """Log ``problem`` once, not at every attempt."""
        if problem != self._problem:
            log.warning(f"Home Assistant: {problem} (trying again)")
        self._problem = problem

    def on_message(self, _client: Any, _data: Any, message: mqtt.MQTTMessage) -> None:
        try:
            if not message.payload:
                return
            if message.topic.startswith(self.topics.base):
                self.command(message)
            elif message.topic not in self._announced:
                self._publish(message.topic, None)  # an entity of a previous run
        except Exception as error:  # it would end the thread
            log.error(f"Home Assistant: error handling {message.topic}: {error}")

    def command(self, message: mqtt.MQTTMessage) -> None:
        """Run the command of ``message``."""
        name = message.topic.rsplit("/", 1)[-1]
        command = self.commands.get(name)
        if message.retain or command is None:
            why = "retained" if message.retain else "not allowed or unknown"
            log.warning(f"Home Assistant: command {name!r} ignored: {why}")
            return
        try:
            run_by(command, _argument(command, message.payload), WHO)
        except Refused as refused:
            log.warning(f"Home Assistant: {name} refused: {refused.message}")
        self.state.forget()
