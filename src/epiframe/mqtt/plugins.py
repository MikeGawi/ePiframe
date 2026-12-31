"""The sensors of the enabled plugins (:meth:`Plugin.sensors`) in Home Assistant.

The hook of a plugin is called once; a plugin enabled or disabled later adds or
removes its sensors at the next look. A key that can't be a topic, or is taken,
is logged and skipped. A value that can't be read is unknown (``None``), logged
once until it can be read again.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from epiframe.core.logs import get_logger
from epiframe.plugins.base import Plugin
from epiframe.plugins.sensors import Sensor, Value

PREFIX = "plugin_"
# allowed in a discovery topic
KEY = re.compile(r"[A-Za-z0-9_-]+")
HOOK = "sensors"

log = get_logger("mqtt")


class Plugins(Protocol):
    """The plugins of the frame."""

    def with_hook(self, hook: str) -> list[Plugin]: ...


@dataclass(frozen=True)
class PluginSensor:
    """A sensor of the plugin in ``folder``."""

    folder: str
    sensor: Sensor

    @property
    def key(self) -> str:
        """In the state message, the discovery topic and the unique id."""
        return f"{PREFIX}{self.folder}_{self.sensor.key}"

    def payload(self) -> dict[str, Any]:
        """The fields of the entity (without the state)."""
        sensor = self.sensor
        fields = {
            "unit_of_measurement": sensor.unit,
            "device_class": sensor.device_class,
            "state_class": sensor.state_class,
            "icon": sensor.icon,
            "options": list(sensor.options),
            "entity_category": "diagnostic" if sensor.diagnostic else "",
        }
        return {"name": sensor.name} | {k: v for k, v in fields.items() if v}


class PluginSensors:
    """The sensors of the enabled plugins, read when wanted."""

    def __init__(self, plugins: Plugins) -> None:
        self.plugins = plugins
        self._made: dict[str, list[PluginSensor]] = {}
        self._failing: set[str] = set()

    def current(self) -> list[PluginSensor]:
        """The sensors of the enabled plugins, in their order."""
        found: dict[str, PluginSensor] = {}
        for plugin in self.plugins.with_hook(HOOK):
            for sensor in self._of(plugin):
                if sensor.key in found:
                    log.warning(f"Home Assistant: sensor {sensor.key} taken, skipped")
                    continue
                found[sensor.key] = sensor
        return list(found.values())

    def _of(self, plugin: Plugin) -> list[PluginSensor]:
        if plugin.folder not in self._made:
            self._made[plugin.folder] = list(_made(plugin))
        return self._made[plugin.folder]

    def values(self, sensors: Iterable[PluginSensor]) -> dict[str, Value]:
        """The value of every sensor by its key."""
        return {sensor.key: self._read(sensor) for sensor in sensors}

    def _read(self, sensor: PluginSensor) -> Value:
        try:
            value = sensor.sensor.value()
        except Exception as error:  # a broken plugin must not stop the client
            if sensor.key not in self._failing:
                log.warning(f"Home Assistant: can't read {sensor.key}: {error}")
            self._failing.add(sensor.key)
            return None
        self._failing.discard(sensor.key)
        return value


def _made(plugin: Plugin) -> Iterable[PluginSensor]:
    """The sensors of ``plugin`` with keys that can be topics."""
    try:
        sensors = list(plugin.sensors())
    except Exception:  # a broken plugin must not stop the client
        log.exception("Plugin %s failed to give its sensors", plugin.name)
        return
    if not KEY.fullmatch(plugin.folder):
        log.warning(f"Home Assistant: plugin folder {plugin.folder!r} can't be a topic")
        return
    for sensor in sensors:
        if KEY.fullmatch(sensor.key):
            yield PluginSensor(plugin.folder, sensor)
        else:
            log.warning(f"Home Assistant: sensor key {sensor.key!r} skipped")
