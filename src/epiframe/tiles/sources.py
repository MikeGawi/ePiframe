"""The tile sources of a frame: the plugins that draw tiles and the weather."""

from typing import TYPE_CHECKING, Protocol

from epiframe.tiles.compose import TileSource, plugin_sources
from epiframe.weather.openweather import Weather
from epiframe.weather.tile import is_tile, weather_source

if TYPE_CHECKING:
    from epiframe.plugins.base import Plugin


class Settings(Protocol):
    def get(self, name: str) -> str: ...

    def getint(self, name: str) -> int: ...


class Plugins(Protocol):
    def with_hook(self, hook: str) -> list["Plugin"]: ...


def tile_sources(
    config: Settings, plugins: Plugins, weather: Weather | None
) -> list[TileSource]:
    """The enabled plugins that draw tiles, and the weather stamp when it is a
    tile (drawing ``weather``)."""
    sources = plugin_sources(plugins.with_hook("draw_tile"))
    if bool(config.getint("show_weather")) and is_tile(config):
        sources.append(weather_source(config, weather))
    return sources
