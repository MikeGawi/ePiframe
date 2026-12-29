"""Settings of ePiframe itself (``config.cfg``).

The option lists and validators come from the modules that use the settings.
"""

from typing import TypedDict

from epiframe.buttons import settings as buttons
from epiframe.config.base import ConfigBase, LegacyEntry
from epiframe.config.property import ConfigProperty, CrossCheck, PropertyType
from epiframe.core import rhythm, schedule
from epiframe.core.network import HTTPS_ENTRIES, check_https, validate_ip
from epiframe.display import icons
from epiframe.display.options import (
    Background,
    Blur,
    ColorMode,
    DisplayType,
    EpaperType,
    PairGap,
)
from epiframe.mqtt.settings import check_link, check_prefix
from epiframe.photos import selection
from epiframe.photos import stamp as info_stamp
from epiframe.photos.queue import MAX_QUEUE
from epiframe.processing import imagemagick
from epiframe.processing.orientation import (
    SAFE_MARGIN_ENTRIES,
    Position,
    check_safe_margins,
)
from epiframe.sources.local import create_directory
from epiframe.temporary.model import Layout
from epiframe.tiles import grid, names
from epiframe.tiles.area import AreaColor
from epiframe.tiles.model import AreaKind
from epiframe.tiles.model import parse_cells as check_area_cells
from epiframe.tiles.theme import ThemeName
from epiframe.weather import tile as weather_tile
from epiframe.weather.openweather import Units
from epiframe.weather.stamp import FontColor
from epiframe.web.extensions import Level

# the checks of the Drive folders and the Telegram token load their client
# libraries only when they run: the processes that only read the configuration
# (the display process of the service, the update) start faster on a Pi Zero


def check_drive_folders(value: str) -> None:
    """Configuration check of the ``drive_folders`` entry."""
    from epiframe.sources import drive  # noqa: PLC0415 - loaded when checked

    drive.folder_ids(value)


def check_telegram_token(token: str) -> None:
    """Configuration check of the ``token`` entry."""
    from epiframe.bot import telegram  # noqa: PLC0415 - loaded when checked

    telegram.check_token(token)


BOOLEAN = PropertyType.BOOLEAN
INTEGER = PropertyType.INTEGER


class _Dependency(TypedDict):
    dependency: str
    dependency_value: str


def _on_display(display_type: str) -> _Dependency:
    """Make an entry active only for the given ``display_type``."""
    return {"dependency": "display_type", "dependency_value": display_type}


def _source_settings() -> list[ConfigProperty]:
    return [
        ConfigProperty("use_local", BOOLEAN),
        ConfigProperty(
            "local_path",
            PropertyType.FILE,
            dependency="use_local",
            convert=create_directory,
        ),
        ConfigProperty("local_subfolders", BOOLEAN, dependency="use_local"),
        ConfigProperty("use_drive", BOOLEAN),
        ConfigProperty(
            "drive_folders",
            PropertyType.STRING_LIST,
            dependency="use_drive",
            delimiter=",",
            check=check_drive_folders,
        ),
        ConfigProperty("drive_key_file", PropertyType.FILE, dependency="use_drive"),
        ConfigProperty("drive_subfolders", BOOLEAN, dependency="use_drive"),
        ConfigProperty("prefetch_photos", INTEGER, min_value=0, max_value=MAX_QUEUE),
    ]


def _general_settings() -> list[ConfigProperty]:
    return [
        ConfigProperty("units", possible=Units.values()),
        ConfigProperty("language", possible=list(names.LANGUAGES)),
        ConfigProperty("photo_convert_path", PropertyType.FILE),
        ConfigProperty("cache_path", convert=create_directory),
        ConfigProperty("log_files", not_empty=False),
        ConfigProperty("convert_bin_path", PropertyType.FILE),
        ConfigProperty("fbi_bin_path", PropertyType.FILE),
        ConfigProperty("network_recovery", BOOLEAN),
        ConfigProperty(
            "network_recovery_after",
            INTEGER,
            dependency="network_recovery",
            min_value=1,
        ),
        ConfigProperty("network_reboot", BOOLEAN, dependency="network_recovery"),
        ConfigProperty("check_new_version", BOOLEAN),
    ]


def _display_settings() -> list[ConfigProperty]:
    spi = _on_display(DisplayType.SPI)
    hdmi = _on_display(DisplayType.HDMI)
    timer_check = CrossCheck(
        schedule.verify, ("start_times", "stop_times", "lat", "lon")
    )
    return [
        ConfigProperty("display_type", possible=DisplayType.values()),
        ConfigProperty("epaper_type", possible=EpaperType.values(), **spi),
        ConfigProperty("epaper_color", possible=ColorMode.values(), **spi),
        ConfigProperty("display", **spi),
        ConfigProperty("tty", INTEGER, min_value=0, **hdmi),
        ConfigProperty("clear_display", BOOLEAN, **spi),
        ConfigProperty("fast_refresh", BOOLEAN, **spi),
        ConfigProperty(
            "full_refresh_every", INTEGER, dependency="fast_refresh", min_value=1
        ),
        ConfigProperty("nightly_cleaning", BOOLEAN, **spi),
        ConfigProperty(
            "nightly_cleaning_time",
            dependency="nightly_cleaning",
            check=schedule.parse_clock,
        ),
        *(ConfigProperty(icon.setting, BOOLEAN) for icon in icons.Icon),
        ConfigProperty(
            "icons_position",
            INTEGER,
            possible=Position.values(),
            cross_check=CrossCheck(
                icons.check_corner, icons.CORNER_CHECK_ENTRIES, warning=True
            ),
        ),
        ConfigProperty("icons_size", INTEGER, min_value=icons.MIN_SIZE),
        ConfigProperty("max_partial_refreshes", INTEGER, min_value=1, **spi),
        *(
            ConfigProperty(
                name,
                INTEGER,
                min_value=0,
                cross_check=CrossCheck(
                    check_safe_margins,
                    (*SAFE_MARGIN_ENTRIES, "image_width", "image_height", "horizontal"),
                ),
            )
            for name in SAFE_MARGIN_ENTRIES
        ),
        ConfigProperty("safe_margin_image", BOOLEAN),
        ConfigProperty("tile_cell", INTEGER, not_empty=False, check=grid.check_cell),
        ConfigProperty("tile_theme", possible=ThemeName.values()),
        ConfigProperty("photo_area", possible=AreaKind.values()),
        ConfigProperty(
            "photo_area_cells",
            dependency="photo_area",
            dependency_value=AreaKind.CELLS.value,
            check=check_area_cells,
        ),
        ConfigProperty("photo_area_color", possible=AreaColor.values()),
        ConfigProperty("message_layout", possible=Layout.values()),
        ConfigProperty(
            "message_strip_rows",
            INTEGER,
            dependency="message_layout",
            dependency_value=Layout.STRIP.value,
            min_value=1,
            max_value=6,
        ),
        ConfigProperty("message_minutes", INTEGER, min_value=1, max_value=10080),
        ConfigProperty("image_minutes", INTEGER, min_value=1, max_value=1440),
        ConfigProperty("slide_interval", INTEGER, min_value=180),
        ConfigProperty("change_times", not_empty=False, check=rhythm.parse_times),
        ConfigProperty("interval_mult", BOOLEAN),
        ConfigProperty("interval_mult_hotword", dependency="interval_mult"),
        ConfigProperty(
            "interval_max_mult", INTEGER, dependency="interval_mult", min_value=1
        ),
        *(
            ConfigProperty(
                name,
                PropertyType.STRING_LIST,
                delimiter=",",
                length=7,
                cross_check=timer_check,
            )
            for name in ("start_times", "stop_times")
        ),
        ConfigProperty("control_display_power", BOOLEAN, **hdmi),
        ConfigProperty("allow_triggers", BOOLEAN),
        ConfigProperty("overlay_interval", INTEGER, min_value=0),
        ConfigProperty("max_partial_area", INTEGER, min_value=0, max_value=100, **spi),
    ]


def _image_settings() -> list[ConfigProperty]:
    spi = _on_display(DisplayType.SPI)
    hdmi = _on_display(DisplayType.HDMI)
    return [
        ConfigProperty("convert", BOOLEAN),
        ConfigProperty(
            "convert_option",
            INTEGER,
            possible=imagemagick.CONVERT_OPTIONS,
            **spi,
        ),
        ConfigProperty("epaper_enhance", BOOLEAN, **spi),
        ConfigProperty("image_width", INTEGER, min_value=1),
        ConfigProperty("image_height", INTEGER, min_value=1),
        ConfigProperty("grayscale", BOOLEAN, **hdmi),
        ConfigProperty("colors_num", INTEGER, min_value=1, not_empty=False, **hdmi),
        ConfigProperty("invert_colors", BOOLEAN),
        ConfigProperty("background_color", possible=Background.values()),
        ConfigProperty(
            "background_blur",
            dependency="background_color",
            dependency_value=(Background.PHOTO, Background.AUTO),
            possible=Blur.values(),
        ),
        ConfigProperty("photo_pairs", BOOLEAN),
        ConfigProperty("pair_gap", dependency="photo_pairs", possible=PairGap.values()),
        ConfigProperty("auto_orientation", BOOLEAN),
        ConfigProperty("horizontal", BOOLEAN),
        ConfigProperty("turned", BOOLEAN, dependency="horizontal"),
        ConfigProperty(
            "rotation",
            INTEGER,
            dependency="horizontal",
            dependency_value="0",
            possible=imagemagick.ROTATIONS,
        ),
        ConfigProperty("auto_gamma", BOOLEAN),
        ConfigProperty("auto_level", BOOLEAN),
        ConfigProperty("normalize", BOOLEAN),
        ConfigProperty("brightness", INTEGER, min_value=-100, max_value=100),
        ConfigProperty("contrast", INTEGER, min_value=-100, max_value=100),
        ConfigProperty(
            "pimoroni_saturation",
            PropertyType.FLOAT,
            min_value=0.0,
            max_value=0.99,
            dependency="epaper_type",
            dependency_value=EpaperType.PIMORONI,
        ),
    ]


def _filtering_settings() -> list[ConfigProperty]:
    times_check = CrossCheck(selection.verify_range, ("photos_from", "photos_to"))
    return [
        ConfigProperty("randomize", BOOLEAN),
        *(
            ConfigProperty(
                name,
                not_empty=False,
                convert=selection.convert_legacy_date,
                check=selection.verify_date,
                cross_check=times_check,
            )
            for name in ("photos_from", "photos_to")
        ),
        ConfigProperty("no_photos", INTEGER, min_value=1, not_empty=False),
        ConfigProperty("sorting", possible=selection.Sorting.values()),
        ConfigProperty(
            "no_series_minutes",
            INTEGER,
            min_value=0,
            max_value=selection.MAX_SERIES_MINUTES,
        ),
        ConfigProperty("new_photos_first", BOOLEAN),
    ]


def _weather_settings() -> list[ConfigProperty]:
    return [
        ConfigProperty("show_weather", BOOLEAN),
        ConfigProperty("apikey", dependency="show_weather"),
        # also for the working hours by the sun
        ConfigProperty("lat", needed_by="show_weather"),
        ConfigProperty("lon", needed_by="show_weather"),
        ConfigProperty(
            "position",
            INTEGER,
            dependency="show_weather",
            possible=[*Position.values(), weather_tile.TILE_POSITION],
        ),
        ConfigProperty("font", INTEGER, dependency="show_weather", min_value=8),
        ConfigProperty(
            "font_color",
            dependency="show_weather",
            possible=FontColor.values(),
        ),
        ConfigProperty(
            "weather_refresh", INTEGER, dependency="show_weather", min_value=0
        ),
    ]


def _photo_info_settings() -> list[ConfigProperty]:
    on = "show_photo_info"
    return [
        ConfigProperty("show_photo_info", BOOLEAN),
        ConfigProperty("info_date", BOOLEAN, dependency=on),
        ConfigProperty("info_place", BOOLEAN, dependency=on),
        ConfigProperty("info_caption", BOOLEAN, dependency=on),
        ConfigProperty(
            "info_position",
            INTEGER,
            possible=[*Position.values(), info_stamp.TILE_POSITION],
            cross_check=CrossCheck(
                info_stamp.check_corner, info_stamp.CORNER_CHECK_ENTRIES, warning=True
            ),
            dependency=on,
        ),
        ConfigProperty("info_font", INTEGER, min_value=8, dependency=on),
        ConfigProperty("info_font_color", possible=FontColor.values(), dependency=on),
    ]


def _telegram_settings() -> list[ConfigProperty]:
    return [
        ConfigProperty("use_telebot", BOOLEAN, reset_needed=True),
        ConfigProperty(
            "token",
            dependency="use_telebot",
            check=check_telegram_token,
            reset_needed=True,
        ),
        ConfigProperty(
            "chat_id",
            PropertyType.INT_LIST,
            not_empty=False,
            dependency="use_telebot",
            delimiter=",",
        ),
        ConfigProperty(
            "notify_chat_id", PropertyType.INT_LIST, not_empty=False, delimiter=","
        ),
    ]


def _notification_settings() -> list[ConfigProperty]:
    return [
        ConfigProperty("notify_offline", BOOLEAN),
        ConfigProperty("notify_disk", BOOLEAN),
        ConfigProperty("notify_temperature", BOOLEAN),
        ConfigProperty("notify_version", BOOLEAN),
        ConfigProperty("notify_digest", not_empty=False, check=schedule.check_clock),
        ConfigProperty("webhook_url", not_empty=False, check=check_link),
        ConfigProperty("webhook_secret", PropertyType.PASSWORD, not_empty=False),
        ConfigProperty("webhook_photo", BOOLEAN),
    ]


def _web_settings() -> list[ConfigProperty]:
    return [
        ConfigProperty("use_web", BOOLEAN, reset_needed=True),
        ConfigProperty(
            "web_host", dependency="use_web", check=validate_ip, reset_needed=True
        ),
        ConfigProperty(
            "web_port",
            INTEGER,
            dependency="use_web",
            min_value=1,
            max_value=65535,
            reset_needed=True,
        ),
        ConfigProperty(
            "web_https",
            BOOLEAN,
            dependency="use_web",
            reset_needed=True,
            cross_check=CrossCheck(check_https, HTTPS_ENTRIES),
        ),
        ConfigProperty(
            "web_https_port",
            INTEGER,
            dependency="web_https",
            min_value=1,
            max_value=65535,
            reset_needed=True,
        ),
        *(
            ConfigProperty(
                name,
                PropertyType.FILE,
                not_empty=False,
                dependency="web_https",
                reset_needed=True,
            )
            for name in ("web_certificate", "web_certificate_key")
        ),
        ConfigProperty("show_stats", BOOLEAN, dependency="use_web"),
        ConfigProperty("dark_theme", BOOLEAN, dependency="use_web"),
    ]


def _home_assistant_settings() -> list[ConfigProperty]:
    return [
        ConfigProperty("use_mqtt", BOOLEAN),
        ConfigProperty("mqtt_host", dependency="use_mqtt"),
        ConfigProperty(
            "mqtt_port", INTEGER, dependency="use_mqtt", min_value=1, max_value=65535
        ),
        ConfigProperty("mqtt_user", dependency="use_mqtt", not_empty=False),
        ConfigProperty(
            "mqtt_password",
            PropertyType.PASSWORD,
            dependency="use_mqtt",
            not_empty=False,
        ),
        ConfigProperty("mqtt_tls", BOOLEAN, dependency="use_mqtt"),
        ConfigProperty("mqtt_name", dependency="use_mqtt"),
        ConfigProperty(
            "home_assistant_url",
            dependency="use_mqtt",
            not_empty=False,
            check=check_link,
        ),
        ConfigProperty(
            "mqtt_level",
            dependency="use_mqtt",
            possible=[level.text for level in Level],
        ),
        ConfigProperty("mqtt_photo", BOOLEAN, dependency="use_mqtt"),
        ConfigProperty(
            "mqtt_discovery_prefix", dependency="use_mqtt", check=check_prefix
        ),
    ]


def _button_settings() -> list[ConfigProperty]:
    commands = [
        ConfigProperty(
            buttons.command_entry(name), dependency="use_buttons", not_empty=False
        )
        for name in buttons.NAMES
    ]
    pins = [
        ConfigProperty(
            buttons.pin_entry(name),
            INTEGER,
            dependency="use_buttons",
            min_value=buttons.LOWEST_PIN,
            max_value=buttons.HIGHEST_PIN,
            cross_check=buttons.pin_check(name),
        )
        for name in buttons.NAMES
    ]
    return [ConfigProperty("use_buttons", BOOLEAN), *commands, *pins]


class ConfigManager(ConfigBase):
    """``config.cfg`` of the frame."""

    LEGACY = (
        # 1.x "Album settings" sort_desc=0/1 became "Filtering" sorting=asc/desc
        LegacyEntry("sort_desc", "sorting", selection.sorting_from_sort_desc),
    )

    def load_settings(self) -> list[ConfigProperty]:
        return [
            *_source_settings(),
            *_general_settings(),
            *_display_settings(),
            *_image_settings(),
            *_filtering_settings(),
            *_weather_settings(),
            *_photo_info_settings(),
            *_telegram_settings(),
            *_notification_settings(),
            *_web_settings(),
            *_home_assistant_settings(),
            *_button_settings(),
        ]
