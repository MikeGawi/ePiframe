"""The tile sources of a frame: the plugins that draw tiles, the weather and the
photo info."""

from typing import TYPE_CHECKING, Protocol

from epiframe.photos import stamp as info_stamp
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
    config: Settings,
    plugins: Plugins,
    weather: Weather | None,
    info: list[str] | None = None,
) -> list[TileSource]:
    """The enabled plugins that draw tiles, the weather stamp when it is a tile
    (drawing ``weather``) and the photo info when it is a tile (its lines)."""
    sources = plugin_sources(plugins.with_hook("draw_tile"))
    if bool(config.getint("show_weather")) and is_tile(config):
        sources.append(weather_source(config, weather))
    return sources + _info_source(config, info)


def _info_source(config: Settings, info: list[str] | None) -> list[TileSource]:
    if not (info_stamp.is_on(config) and info_stamp.is_tile(config)):
        return []
    return [info_stamp.info_source(info or [])]
