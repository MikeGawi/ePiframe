"""The sensors of plugins in Home Assistant (:meth:`Plugin.sensors`, 2.7).

Plain data for the plugins; :mod:`epiframe.mqtt.plugins` announces them and
reads their values.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

Value = float | int | str | None


@dataclass(frozen=True)
class Sensor:
    """A sensor of a plugin: an entity of the frame's device in Home Assistant.

    ``key``: unique in the plugin, letters, digits, ``_`` and ``-``;
    ``name``: shown under the frame's device, clear on its own (e.g. "Outdoor
    PM2.5"); ``value``: reads the value (``None``: unknown), called in the
    service about every minute: read what :meth:`Plugin.refresh` saved, don't
    ask a service there. The other fields are those of Home Assistant:
    ``unit`` (``unit_of_measurement``), ``device_class`` (e.g. ``pm25``,
    ``temperature``, ``enum``), ``state_class`` (``measurement`` for the
    history graphs of a number), ``icon`` (``mdi:...``), ``options`` (the
    values of an ``enum``), ``diagnostic`` (in the diagnostic entities).
    """

    key: str
    name: str
    value: Callable[[], Value]
    unit: str = ""
    device_class: str = ""
    state_class: str = ""
    icon: str = ""
    options: Sequence[str] = ()
    diagnostic: bool = False
