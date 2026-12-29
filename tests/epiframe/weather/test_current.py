import json
from pathlib import Path

import pytest

from epiframe.weather.current import (
    FORECAST_AGE,
    current_weather,
    forecast_file,
    forecast_weather,
)
from epiframe.weather.openweather import Slot, Weather, WeatherError

NOW = 1_700_000_000.0
WEATHER = Weather(21.0, "01d")
SLOTS = [Slot(int(NOW) + hours * 3600, 10.0 + hours, "02n") for hours in (0, 3, 6)]


class Config:
    def __init__(self, folder: Path, **values: str) -> None:
        self.values = {
            "apikey": "key",
            "lat": "53.2",
            "lon": "7.7",
            "units": "metric",
            "cache_path": str(folder),
        } | values

    def get(self, name: str) -> str:
        return self.values[name]


class Fetches:
    """Fake requests: the current weather (``None``: no internet) and the forecast."""

    def __init__(self, weather: Weather | None, slots: list[Slot] | None) -> None:
        self.weather = weather
        self.slots = slots
        self.forecasts = 0

    def current(self, *request: str) -> Weather:
        if self.weather is None:
            raise WeatherError("No connection to the weather service")
        return self.weather

    def forecast(self, *request: str) -> list[Slot]:
        self.forecasts += 1
        if self.slots is None:
            raise WeatherError("No forecast")
        return self.slots


def weather(config: Config, fetches: Fetches, now: float = NOW) -> Weather:
    return current_weather(
        config, now, fetch=fetches.current, forecast=fetches.forecast
    )


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(tmp_path / "cache")


def test_current_weather_stores_the_forecast(config: Config) -> None:
    fetches = Fetches(WEATHER, SLOTS)

    assert weather(config, fetches) == WEATHER
    assert weather(config, fetches, NOW + FORECAST_AGE - 1) == WEATHER

    assert fetches.forecasts == 1  # not again before it is old
    stored = json.loads(forecast_file(config).read_text())
    assert stored["place"] == {"lat": "53.2", "lon": "7.7", "units": "metric"}
    weather(config, fetches, NOW + FORECAST_AGE)
    assert fetches.forecasts == 2


def test_offline_the_stored_forecast(config: Config) -> None:
    weather(config, Fetches(WEATHER, SLOTS))
    offline = Fetches(None, None)

    assert weather(config, offline, NOW + 3 * 3600 + 1000) == Weather(13.0, "02n", True)
    assert weather(config, offline, NOW - 5000) == Weather(10.0, "02n", True)
    with pytest.raises(WeatherError, match="No connection"):
        weather(config, offline, NOW + 6 * 3600 + 5401)  # after the forecast


def test_forecast_of_another_place(config: Config, tmp_path: Path) -> None:
    weather(config, Fetches(WEATHER, SLOTS))
    moved = Config(tmp_path / "cache", lat="50.0")

    assert forecast_weather(moved, NOW) is None
    fetches = Fetches(WEATHER, SLOTS)
    weather(moved, fetches)
    assert fetches.forecasts == 1  # stored again for the new place


def test_no_forecast_stored(config: Config) -> None:
    assert forecast_weather(config, NOW) is None
    forecast_file(config).parent.mkdir()
    forecast_file(config).write_text("[broken")
    assert forecast_weather(config, NOW) is None
    forecast_file(config).write_text("[]")
    assert forecast_weather(config, NOW) is None
    forecast_file(config).write_text(json.dumps({"place": None}))
    assert forecast_weather(config, NOW) is None


def test_broken_slots(config: Config) -> None:
    weather(config, Fetches(WEATHER, SLOTS))
    stored = json.loads(forecast_file(config).read_text())
    forecast_file(config).write_text(json.dumps(stored | {"slots": [{"x": 1}]}))

    assert forecast_weather(config, NOW) is None


def test_forecast_failure_is_only_logged(
    config: Config, caplog: pytest.LogCaptureFixture
) -> None:
    assert weather(config, Fetches(WEATHER, None)) == WEATHER

    assert "The weather forecast wasn't stored: No forecast" in caplog.messages
    assert not forecast_file(config).exists()
