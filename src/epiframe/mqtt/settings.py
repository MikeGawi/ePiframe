"""The ``[Home Assistant]`` settings and the MQTT topics of the frame."""

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

from epiframe.config.property import ValueSource
from epiframe.web.extensions import Level

MACHINE_ID = Path("/etc/machine-id")


def check_prefix(value: str) -> None:
    """Configuration check of the ``mqtt_discovery_prefix`` entry."""
    if any(character in value for character in "+#") or value != value.strip("/ "):
        raise ValueError("it can't have + or #, or start or end with /")


def check_link(value: str) -> None:
    """Configuration check of the ``home_assistant_url`` (a link of the WebUI, so
    only a web address) and ``webhook_url`` entries."""
    if value and not re.fullmatch(r"https?://[^\s/?#]+\S*", value):
        raise ValueError(
            "it must be a web address, e.g. http://homeassistant.local:8123"
        )


def frame_id(path: Path = MACHINE_ID) -> str:
    """The id of the frame in the topics: the same after a restart or a new name,
    different for every frame (a hash: the machine id itself is private)."""
    try:
        machine = path.read_text().strip()
    except OSError:
        machine = ""
    return hashlib.sha256(f"ePiframe {machine or uuid.getnode()}".encode()).hexdigest()[
        :12
    ]


@dataclass(frozen=True)
class MqttSettings:
    """The broker and what the frame shares with it."""

    enabled: bool
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    tls: bool
    prefix: str  # of the discovery topics
    name: str  # of the device in Home Assistant
    level: Level  # what Home Assistant may do
    photo: bool  # send the displayed photo

    @classmethod
    def from_config(cls, config: ValueSource) -> Self:
        return cls(
            enabled=bool(config.getint("use_mqtt")),
            host=config.get("mqtt_host"),
            port=config.getint("mqtt_port"),
            user=config.get("mqtt_user"),
            password=config.get("mqtt_password"),
            tls=bool(config.getint("mqtt_tls")),
            prefix=config.get("mqtt_discovery_prefix"),
            name=config.get("mqtt_name"),
            level=Level.of(config.get("mqtt_level")),
            photo=bool(config.getint("mqtt_photo")),
        )

    @property
    def place(self) -> tuple[str, int, str]:
        """Where the entities are announced."""
        return self.host, self.port, self.prefix


@dataclass(frozen=True)
class Topics:
    """The topics of the frame with the id ``frame``."""

    frame: str
    prefix: str

    @property
    def node(self) -> str:
        """The name of the frame in the discovery topics and the unique ids."""
        return f"epiframe_{self.frame}"

    @property
    def base(self) -> str:
        return f"epiframe/{self.frame}"

    @property
    def state(self) -> str:
        return f"{self.base}/state"

    @property
    def availability(self) -> str:
        return f"{self.base}/availability"

    @property
    def photo(self) -> str:
        return f"{self.base}/photo"

    def command(self, name: str) -> str:
        """The topic that runs the command ``name`` (``+``: any)."""
        return f"{self.base}/command/{name}"

    def discovery(self, platform: str, key: str) -> str:
        """The topic that announces an entity (``+``: any)."""
        return f"{self.prefix}/{platform}/{self.node}/{key}/config"
