"""The weather for the stamp: the current one, else the stored forecast.

While online the 5-day / 3-hour forecast of OpenWeather is stored too
(``forecast.json`` in ``cache_path``), again after :data:`FORECAST_AGE`. Without
the current weather (no internet) the forecast point nearest to now (at most
half of its 3 hours away) is used: ``Weather.forecast``, the stamp marks it
(``~21°C``). After the forecast's 5 days there is no stamp. A forecast of other
coordinates or units is not used.
"""

import json
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Protocol

from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.weather.openweather import (
    Slot,
    Weather,
    WeatherError,
    fetch_forecast,
    fetch_weather,
)

FORECAST_FILE = "forecast.json"
FORECAST_AGE = 3 * 3600  # seconds: the forecast is fetched again after it
HALF_SLOT = 3 * 3600 // 2  # seconds: a point stands for 1.5 hours on each side

log = get_logger("update")


class Settings(Protocol):
    def get(self, name: str) -> str: ...


def forecast_file(config: Settings) -> Path:
    return Path(config.get("cache_path")) / FORECAST_FILE


def _request(config: Settings) -> tuple[str, str, str, str]:
    return (
        config.get("apikey"),
        config.get("lat"),
        config.get("lon"),
        config.get("units"),
    )


def _place(config: Settings) -> dict[str, str]:
    """What a stored forecast must match."""
    return {
        "lat": config.get("lat"),
        "lon": config.get("lon"),
        "units": config.get("units"),
    }


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _slots(data: dict[str, Any]) -> list[Slot]:
    try:
        return [Slot(**slot) for slot in data["slots"]]
    except (KeyError, TypeError):
        return []


def _fresh(stored: dict[str, Any] | None, config: Settings, now: float) -> bool:
    """Whether ``stored`` is a forecast of these settings, younger than
    :data:`FORECAST_AGE`."""
    if stored is None or stored.get("place") != _place(config):
        return False
    return now - float(stored.get("fetched", 0)) < FORECAST_AGE


def _store(config: Settings, now: float, fetch: Callable[..., list[Slot]]) -> None:
    """Fetch the forecast if the stored one is old or of other settings
    (a failure is only logged: the current weather is there)."""
    path = forecast_file(config)
    if _fresh(_read(path), config, now):
        return
    try:
        slots = fetch(*_request(config))
        content = {
            "fetched": now,
            "place": _place(config),
            "slots": [asdict(slot) for slot in slots],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(path, json.dumps(content))
    except Exception as error:  # e.g. a full SD card: the weather is there
        log.warning(f"The weather forecast wasn't stored: {error}")


def forecast_weather(config: Settings, now: float) -> Weather | None:
    """The stored forecast for ``now`` (``None``: none for now or here)."""
    stored = _read(forecast_file(config))
    if stored is None or stored.get("place") != _place(config):
        return None
    slot = _nearest(_slots(stored), now)
    return None if slot is None else Weather(slot.temperature, slot.icon, forecast=True)


def _nearest(slots: list[Slot], now: float) -> Slot | None:
    """The point of ``slots`` that stands for ``now`` (none: out of the forecast)."""
    near = [slot for slot in slots if abs(slot.time - now) <= HALF_SLOT]
    return min(near, key=lambda slot: abs(slot.time - now), default=None)


def current_weather(
    config: Settings,
    now: float | None = None,
    *,
    fetch: Callable[..., Weather] = fetch_weather,
    forecast: Callable[..., list[Slot]] = fetch_forecast,
) -> Weather:
    """The current weather (the forecast stored meanwhile), else the stored
    forecast; raise the ``WeatherError`` of the current weather without one."""
    now = time.time() if now is None else now
    try:
        weather = fetch(*_request(config))
    except WeatherError:
        stored = forecast_weather(config, now)
        if stored is None:
            raise
        log.info("No current weather: the stored forecast is shown")
        return stored
    _store(config, now, forecast)
    return weather
