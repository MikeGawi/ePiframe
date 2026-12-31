import logging
from collections.abc import Sequence
from typing import Any
from unittest.mock import MagicMock

import pytest

from epiframe.mqtt.plugins import PluginSensor, PluginSensors
from epiframe.plugins.sensors import Sensor

PM = Sensor(
    "pm2_5",
    "Outdoor PM2.5",
    lambda: 12.5,
    unit="µg/m³",
    device_class="pm25",
    state_class="measurement",
)


def plugin(folder: str, sensors: Sequence[Sensor] | Exception) -> Any:
    fake = MagicMock(folder=folder)
    fake.name = folder.title()
    if isinstance(sensors, Exception):
        fake.sensors.side_effect = sensors
    else:
        fake.sensors.return_value = sensors
    return fake


def of(*plugins: Any) -> PluginSensors:
    manager = MagicMock()
    manager.with_hook.return_value = list(plugins)
    return PluginSensors(manager)


def manager(sensors: PluginSensors) -> Any:
    return sensors.plugins


def test_key_and_payload() -> None:
    sensor = PluginSensor("weather", PM)

    assert sensor.key == "plugin_weather_pm2_5"
    assert sensor.payload() == {
        "name": "Outdoor PM2.5",
        "unit_of_measurement": "µg/m³",
        "device_class": "pm25",
        "state_class": "measurement",
    }


def test_payload_of_an_enum_in_the_diagnostics() -> None:
    phase = Sensor(
        "phase",
        "Moon phase",
        lambda: "full",
        device_class="enum",
        icon="mdi:moon-full",
        options=("new", "full"),
        diagnostic=True,
    )

    assert PluginSensor("sky", phase).payload() == {
        "name": "Moon phase",
        "device_class": "enum",
        "icon": "mdi:moon-full",
        "options": ["new", "full"],
        "entity_category": "diagnostic",
    }


def test_the_hook_is_called_once() -> None:
    weather = plugin("weather", [PM])
    sensors = of(weather)

    assert sensors.current() == [PluginSensor("weather", PM)]
    assert sensors.current() == [PluginSensor("weather", PM)]
    weather.sensors.assert_called_once_with()
    manager(sensors).with_hook.assert_called_with("sensors")


def test_broken_and_wrong_sensors_are_skipped(caplog: pytest.LogCaptureFixture) -> None:
    other = Sensor("pm2_5", "Other", lambda: 1)
    sensors = of(
        plugin("broken", RuntimeError("no")),
        plugin("my.plugin", [PM]),
        plugin("weather", [PM, Sensor("a b", "Space", lambda: 1)]),
        plugin("weather", [other]),  # the same folder twice: the first one counts
    )

    with caplog.at_level(logging.WARNING):
        assert sensors.current() == [PluginSensor("weather", PM)]

    assert "Plugin Broken failed to give its sensors" in caplog.text
    assert "plugin folder 'my.plugin' can't be a topic" in caplog.text
    assert "sensor key 'a b' skipped" in caplog.text
    assert "sensor plugin_weather_pm2_5 taken, skipped" in caplog.text


def test_values_and_a_failing_one_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    results: list[Any] = [OSError("no file"), OSError("no file"), 7]

    def read() -> Any:
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    sensors = of(plugin("weather", [PM, Sensor("aqi", "Air", read)]))
    current = sensors.current()

    with caplog.at_level(logging.WARNING):
        assert sensors.values(current) == {
            "plugin_weather_pm2_5": 12.5,
            "plugin_weather_aqi": None,
        }
        assert sensors.values(current)["plugin_weather_aqi"] is None
    assert caplog.text.count("can't read plugin_weather_aqi: no file") == 1

    assert sensors.values(current)["plugin_weather_aqi"] == 7
    results.append(OSError("again"))
    with caplog.at_level(logging.WARNING):
        assert sensors.values(current)["plugin_weather_aqi"] is None
    assert "can't read plugin_weather_aqi: again" in caplog.text
