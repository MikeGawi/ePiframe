"""A frame in ``tmp_path`` and the client with a broker that only remembers."""

import threading
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock, create_autospec

import paho.mqtt.client as mqtt
import pytest

from epiframe.mqtt import client as client_module
from epiframe.mqtt.client import HomeAssistant
from epiframe.service.frame import Frame

# fixtures used by the tests of this directory
from tests.epiframe.service.conftest import (  # noqa: F401
    MakeFrame,
    make_frame,
    plugins,
    triggers,
)

FRAME_ID = "0123456789ab"
BASE = f"epiframe/{FRAME_ID}"

MakeClient = Callable[..., HomeAssistant]


@pytest.fixture(autouse=True)
def known_frame(monkeypatch: pytest.MonkeyPatch, plugins: MagicMock) -> None:  # noqa: F811
    monkeypatch.setattr(client_module, "frame_id", lambda: FRAME_ID)
    plugins.return_value.with_hook.return_value = []


@pytest.fixture
def make_mqtt_frame(make_frame: MakeFrame) -> MakeFrame:  # noqa: F811
    def make(**entries: str) -> Frame:
        frame = make_frame(**({"use_mqtt": "1", "mqtt_host": "broker"} | entries))
        hdmi: Any = frame.hdmi
        hdmi.state.return_value = True
        return frame

    return make


@pytest.fixture
def make_client(make_mqtt_frame: MakeFrame) -> MakeClient:
    """``make_client(**entries)``: not connected, ``client.client`` is a mock."""

    def make(**entries: str) -> HomeAssistant:
        paho: Any = create_autospec(mqtt.Client, instance=True)
        return HomeAssistant(make_mqtt_frame(**entries), threading.Event(), paho)

    return make
