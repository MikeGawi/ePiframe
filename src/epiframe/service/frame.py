"""The frame as the service, the WebUI and the Telegram bot see it.

:class:`Frame` (was the 1.x ``BackendManager``) holds the configuration (reloaded
when the file changes), the working hours and the display time multiplier, knows
when the photo changes next and where the photo files are, and passes photo
change requests (:class:`Trigger`) to the service, which runs an update
(``epiframe prepare``) and shows the photo.
The service's threads share one frame.
"""

import glob
import os
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

from epiframe.config import manager as config_manager
from epiframe.config import paths
from epiframe.config.changes import Change, UnsavedSettings, change
from epiframe.config.property import Choice, ConfigError
from epiframe.core import system
from epiframe.core.files import last_modified
from epiframe.core.interval import IntervalMultiplier
from epiframe.core.pidfile import holder_runs
from epiframe.core.rhythm import AtTimes, ByInterval, Rhythm, local, parse_times
from epiframe.core.schedule import DELIMITER, WeeklySchedule
from epiframe.display.hdmi import HdmiPower
from epiframe.display.options import DisplayType
from epiframe.photos.index import PhotoIndex
from epiframe.photos.info import PhotoInfo, info_file
from epiframe.plugins.manager import PluginManager
from epiframe.service.commands import (
    Command,
    Commands,
    add_plugin_actions,
    frame_commands,
)
from epiframe.service.setting_commands import setting_commands
from epiframe.service.temporary_commands import temporary_commands
from epiframe.service.timetable import Timetable
from epiframe.service.upload_commands import upload_commands
from epiframe.temporary.model import Content, ContentFile, picture_file
from epiframe.update.pipeline import clean_file
from epiframe.uploads.queue import Added, Options, UploadQueue
from epiframe.weather.openweather import Units

BUSY = "Busy"
IDLE = "Idle"
NEVER = "never (check start_times, stop_times and change_times)"
CHANGING = "now (changing the photo)"
HELD = "on hold (until it is resumed)"
ON_HOLD = " (on hold)"
SHOWING = "{} until {}\nthen the photo again"


class Trigger(Enum):
    """A photo change asked for from outside the schedule (WebUI, bot, API)."""

    NEXT_PHOTO = ("prepare",)
    PREVIOUS = ("prepare", "--previous")  # the photo shown before, again
    REDISPLAY = ("prepare", "--again")  # the downloaded photo again
    CALIBRATE = ("prepare", "--calibrate")  # the safe area pattern instead of the photo
    TEST_PATTERN = ("prepare", "--pattern")  # the test pattern of the display
    WELCOME = ("prepare", "--welcome")  # the address of the WebUI, no photos yet
    # the overlays again (a plugin's picture changed): the photo and its time stay
    OVERLAYS = ("prepare", "--overlays")
    # the temporary content (a message, an image): the photo and its time stay
    TEMPORARY = ("prepare", "--temporary")

    @property
    def arguments(self) -> tuple[str, ...]:
        """``epiframe`` arguments that do it."""
        return tuple(self.value)


class Care(Enum):
    """Care for the display (the photo doesn't change)."""

    CLEAN = "clean"  # clear the ghosting, then the same photo again
    SHOW = "show"  # the same photo again (an HDMI screen forgets it at a restart)
    STORAGE = "storage"  # leave the panel white and power off


class Wake(Enum):
    """The scheduler looks at the timetable now (not only once a minute)."""

    CHECK = "check"


Request = Trigger | Care | Wake
TriggerHandler = Callable[[Request], None]


def _now() -> datetime:
    return datetime.now().astimezone()


def _clock(moment: datetime, now: datetime) -> str:
    """``18:00``, another day ``2026-12-16 18:00``."""
    same_day = local(moment).date() == local(now).date()
    return moment.strftime("%H:%M" if same_day else "%Y-%m-%d %H:%M")


def timestamp_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d at %H:%M:%S")


def _period_text(delta: timedelta) -> str:
    hours, rest = divmod(delta.seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    parts = [f"{delta.days} days"] if delta.days else []
    if delta.days or hours:
        parts.append(f"{hours} hours")
    return " ".join(["in", *parts, f"{minutes} mins {seconds} secs"])


def next_update_text(
    when: datetime | None, now: datetime, *, held: bool = False
) -> str:
    """``at 12:00:00`` (another day: ``2026-11-25 at 12:00:00``) and, on a second
    line, ``in 1 hours 5 mins 0 secs`` (as 1.x); :data:`CHANGING` once the time
    has come (the next time is set when the photo change has ended, which takes
    about a minute on a Pi Zero). ``held``: the photo is on hold."""
    if when is None:
        return HELD if held else NEVER
    same_day = local(when).date() == local(now).date()
    time = when.strftime("at %H:%M:%S") if same_day else timestamp_text(when)
    period = _period_text(when - now) if when > now else CHANGING
    return f"{time}{ON_HOLD * held}\n{period}"


def _after_hold(own: list[Command], temporary: list[Command]) -> list[Command]:
    """The commands of ePiframe with those of the temporary content right after
    Hold Photo (the order of the Tools page, the bot menu and the API)."""
    place = [command.name for command in own].index("hold") + 1
    return [*own[:place], *temporary, *own[place:]]


class Frame:
    """The frame with the configuration in ``config_file``.

    ``on_trigger`` is called with every photo change request; ``root`` is the
    ePiframe directory (WebUI templates and static files).
    """

    def __init__(
        self,
        on_trigger: TriggerHandler,
        config_file: str | os.PathLike[str] = paths.CONFIG_FILE,
        root: str | os.PathLike[str] = paths.EPIFRAME_DIR,
        *,
        plugins_dir: str | os.PathLike[str] = paths.PLUGINS_DIR,
        hdmi: HdmiPower | None = None,
    ) -> None:
        self.on_trigger = on_trigger
        self.config_file = Path(config_file)
        self.root = Path(root)
        self.hdmi = hdmi or HdmiPower()
        self._refresh_lock = threading.Lock()  # the service's threads refresh
        self._settings_lock = threading.Lock()  # one change_settings at a time
        self._changing = threading.Event()  # set by the service: changing()
        self._commands: Commands | None = None
        self._commands_lock = threading.Lock()  # the WebUI and the bot ask
        self._load()
        self.timetable = Timetable(paths.SCHEDULE_FILE)
        self.temporary_file = ContentFile(paths.TEMPORARY_FILE)
        self.uploads = UploadQueue(paths.UPLOAD_DIR)
        self.next_update: datetime | None = None  # set by the photo scheduler
        self.plugins = PluginManager(Path(plugins_dir), self.config)

    # ------------------------------------------------------------ configuration

    def saved_config(self) -> config_manager.ConfigManager:
        """The configuration as it is in the file (:attr:`config` may have unsaved
        changes of the WebUI)."""
        return config_manager.ConfigManager(self.config_file, paths.CONFIG_FILE_DEFAULT)

    def change_settings(self, values: Mapping[str, Choice]) -> Change:
        """Check and save the new ``values`` of settings (all or nothing).

        Raises :class:`~epiframe.config.changes.ChangeError` for wrong values and
        :class:`UnsavedSettings` while the WebUI has unsaved changes (the reload
        would drop them).
        """
        with self._settings_lock:
            self.refresh()
            if self.config.unsaved:
                raise UnsavedSettings
            config = self.saved_config()
            done = change(config, values)
            if done.changed:
                config.save()
                self.refresh()
            return done

    def _load(self) -> None:
        self._config_time = last_modified(self.config_file)
        try:
            self.config = self.saved_config()
        except Exception as error:
            raise ConfigError(
                f"Error loading {self.config_file} configuration file! {error}"
            ) from error
        self.multiplier = IntervalMultiplier(self.config.get("interval_mult_file"))
        self.schedule = WeeklySchedule.from_strings(
            self.config.get("start_times").split(DELIMITER),
            self.config.get("stop_times").split(DELIMITER),
            (self.config.get("lat"), self.config.get("lon")),
        )
        self.change_times = parse_times(self.config.get("change_times"))

    def refresh(self) -> None:
        """Reload the configuration if the file changed (or can't be checked)."""
        with self._refresh_lock:
            modified = last_modified(self.config_file)
            if modified is None or modified != self._config_time:
                self._load()

    def _enabled(self, name: str) -> bool:
        return bool(self.config.getint(name))

    @property
    def slide_interval(self) -> int:
        """Seconds between photo changes."""
        return self.config.getint("slide_interval")

    @property
    def metric(self) -> bool:
        return Units.is_metric(self.config.get("units"))

    @property
    def token(self) -> str:
        return self.config.get("token")

    @property
    def chat_id(self) -> str:
        return self.config.get("chat_id")

    @property
    def notify_chat_id(self) -> str:
        return self.config.get("notify_chat_id")

    @property
    def webhook_url(self) -> str:
        return self.config.get("webhook_url")

    @property
    def webhook_secret(self) -> str:
        return self.config.get("webhook_secret")

    @property
    def webhook_photo(self) -> bool:
        return self._enabled("webhook_photo")

    def temperature_text(self, celsius: float) -> str:
        """``celsius`` in the ``units`` of the settings."""
        return system.degrees(celsius, metric=self.metric)

    @property
    def interval_enabled(self) -> bool:
        return self._enabled("interval_mult")

    @property
    def max_interval(self) -> int:
        return self.config.getint("interval_max_mult")

    @property
    def triggers_enabled(self) -> bool:
        """Whether triggers change the photo during off hours too."""
        return self._enabled("allow_triggers")

    @property
    def web_enabled(self) -> bool:
        return self._enabled("use_web")

    @property
    def telegram_enabled(self) -> bool:
        return self._enabled("use_telebot")

    @property
    def mqtt_enabled(self) -> bool:
        return self._enabled("use_mqtt")

    @property
    def buttons_enabled(self) -> bool:
        return self._enabled("use_buttons")

    @property
    def stats_enabled(self) -> bool:
        return self._enabled("show_stats")

    @property
    def commands(self) -> Commands:
        """The commands of ePiframe and the actions of the plugins (made once:
        the plugins' ``add_action`` runs once)."""
        with self._commands_lock:
            if self._commands is None:
                own = _after_hold(
                    frame_commands(self),
                    [*temporary_commands(self), *upload_commands(self)],
                )
                commands = Commands([*own, *setting_commands(self)])
                add_plugin_actions(commands, self.plugins.with_hook("add_action"), self)
                self._commands = commands
            return self._commands

    @property
    def stats_file(self) -> Path:
        """The statistics database (``epiframe.stats.store``)."""
        return Path(self.config.get("stats_db_file"))

    @property
    def log_file(self) -> Path:
        """The log of the current day."""
        return Path(self.config.get("log_files"))

    # ------------------------------------------------------------- photo change

    @contextmanager
    def changing(self) -> Iterator[None]:
        """The service changes the photo: the update and the display refresh."""
        self._changing.set()
        try:
            yield
        finally:
            self._changing.clear()

    @property
    def busy(self) -> bool:
        """Whether the photo changes now: the service changes it (the update and
        the display refresh) or an update runs (the process of its PID file; also
        one started in a terminal)."""
        return self._changing.is_set() or holder_runs(self.config.get("pid_file"))

    @property
    def state(self) -> str:
        return BUSY if self.busy else IDLE

    def working(self, now: datetime | None = None) -> bool:
        """Whether ``now`` is within the working hours."""
        return self.schedule.is_active(local(now or _now()))

    def restore(self) -> bool:
        """Go on with the photo of the previous run of the service; return whether
        there is one (otherwise the photo changes right away)."""
        self.timetable.load()
        if self.timetable.changed and self.current_file():
            return True
        self.timetable.changed = None
        self.multiplier.remove()  # it belongs to a photo shown long ago
        return False

    def schedule_next(self, now: datetime | None = None) -> None:
        """Set :attr:`next_update`: a slide interval (times the multiplier) after
        the last photo change or the next of the ``change_times``, within the
        working hours."""
        now = now or _now()
        following = self.timetable.following(now, self._rhythm(), self.schedule)
        self.next_update = self._upload_end(following, now)

    def _upload_end(self, following: datetime | None, now: datetime) -> datetime | None:
        """An uploaded photo with its own time (``2h``, ``18:00``) changes at its
        end, unless it is on hold."""
        until = self.uploads.shown_until()
        if until is None or following is None or self.timetable.held(now):
            return following
        return until

    def _rhythm(self) -> Rhythm:
        multiplier = self.multiplier.read() if self.interval_enabled else 1
        multiplier = max(multiplier, 1)
        if self.change_times:
            return AtTimes(self.change_times, self.schedule, multiplier)
        return ByInterval(
            timedelta(seconds=self.slide_interval * multiplier), self.schedule
        )

    def next_update_text(self, now: datetime | None = None) -> str:
        now = now or _now()
        content = self.temporary
        if content is not None and content.active(now):
            return SHOWING.format(content.kind.label, _clock(content.until, now))
        held = self.timetable.held(now)
        return next_update_text(self.next_update, now, held=held)

    @property
    def held(self) -> bool:
        """Whether the photo is on hold (no scheduled photo changes)."""
        return self.timetable.held(_now())

    def hold(self, until: datetime) -> None:
        """Keep the photo ``until`` then (``hold.FOREVER``: until :meth:`release`);
        a photo asked for is shown and is on hold instead."""
        self.timetable.hold(until)
        self.on_trigger(Wake.CHECK)

    def release(self) -> None:
        """End the hold and the temporary content: a photo whose time has passed
        changes right away."""
        now = _now()
        self.timetable.release(now)
        content = self.temporary
        if content is not None and content.active(now):
            self.temporary_file.save(content.ended(now))
        self.on_trigger(Wake.CHECK)

    # ------------------------------------------------------- temporary content

    @property
    def temporary(self) -> Content | None:
        """The temporary content (maybe ended: the photo comes back then)."""
        return self.temporary_file.read()

    def show_temporary(self, content: Content) -> None:
        """Show ``content`` instead of the photo until its end; the scheduled photo
        changes wait meanwhile (see :mod:`epiframe.temporary.model`)."""
        self.temporary_file.save(content)
        self.on_trigger(Trigger.TEMPORARY)

    def extend_temporary(self, owner: str, until: datetime) -> bool:
        """Show the temporary content of ``owner`` (a plugin folder) until
        ``until`` instead, without drawing it again; return whether it is still
        shown (else: another content or none, or it ended, e.g. resumed)."""
        content = self.temporary
        now = _now()
        if content is None or content.owner != owner or not content.active(now):
            return False
        self.temporary_file.save(replace(content, until=until))
        return True

    def end_temporary(self) -> None:
        """Forget the temporary content (the photo is shown, or comes now)."""
        self.temporary_file.remove()

    def temporary_picture(self) -> Path | None:
        """The picture of the temporary content, if it is made."""
        path = picture_file(self.path("photo_convert_filename"))
        return path if path.is_file() else None

    def shown_file(self, now: datetime | None = None) -> Path | None:
        """What the display shows: the picture of the temporary content while it
        lasts, otherwise the converted photo."""
        content = self.temporary
        picture = self.temporary_picture()
        if content is not None and content.active(now or _now()) and picture:
            return picture
        return self.current_file()

    def clean_photo(self) -> bool:
        """Whether the clean converted photo is there (the overlays can be put on
        it again)."""
        return clean_file(self.path("photo_convert_filename")).is_file()

    def next_photo(self) -> None:
        self._trigger(Trigger.NEXT_PHOTO)

    def previous_photo(self) -> None:
        """Show the photo shown before (each time one further back)."""
        self._trigger(Trigger.PREVIOUS)

    @property
    def has_previous(self) -> bool:
        """Whether a photo shown before can be shown again."""
        path = Path(self.config.get("photo_db_file"))
        if not path.is_file():
            return False
        with PhotoIndex(path) as index:
            return index.previous(index.on_frame()) is not None

    def upload(
        self,
        content: bytes,
        extension: str,
        options: Options,
        *,
        sender: str = "",
        group: str = "",
    ) -> Added:
        """Put the uploaded photo ``content`` into the queue of the uploads: it is
        shown now when no upload is on the frame and none waits (see
        :mod:`epiframe.uploads.queue`)."""
        added = self.uploads.add(content, extension, options, sender, group)
        if added.at_once:
            self.next_photo()
        return added

    def photo_caption(self) -> str:
        """The caption of the photo on the frame for the bot (its date, place,
        caption and source)."""
        info = PhotoInfo.read(info_file(self.path("photo_convert_filename")))
        return info.bot_caption(self.config.get("language"))

    def redisplay(self) -> None:
        """Convert and show the downloaded photo again (e.g. a new one uploaded)."""
        self._trigger(Trigger.REDISPLAY)

    def overlays(self) -> None:
        """Put the overlays on the photo again (a plugin's picture changed); the
        photo, its display time and the next change stay."""
        self.on_trigger(Trigger.OVERLAYS)

    def calibrate(self) -> None:
        """Show the pattern of the safe area (safe_margin_* settings) until the
        next photo change."""
        self._trigger(Trigger.CALIBRATE)

    def test_pattern(self) -> None:
        """Show the test pattern of the display until the next photo change."""
        self._trigger(Trigger.TEST_PATTERN)

    @property
    def epaper(self) -> bool:
        """Whether the display is an e-Paper one."""
        return not DisplayType.is_hdmi(self.config.get("display_type"))

    def clean(self) -> None:
        """Clear the ghosting of the e-Paper panel and show the photo again."""
        self.on_trigger(Care.CLEAN)

    def store(self) -> None:
        """Leave the e-Paper panel white and power off the frame."""
        self.on_trigger(Care.STORAGE)

    def _trigger(self, trigger: Trigger) -> None:
        self.multiplier.remove()
        self.on_trigger(trigger)

    # -------------------------------------------------------------------- files

    def path(self, name: str) -> Path:
        """The file named by the ``name`` setting in ``photo_convert_path``."""
        return Path(self.config.get("photo_convert_path"), self.config.get(name))

    def file(self, name: str) -> Path | None:
        """:meth:`path` if the file exists."""
        path = self.path(name)
        return path if path.is_file() else None

    def modified(self, name: str) -> float:
        """Modification time of :meth:`path`, ``0`` if there is no file."""
        return last_modified(self.path(name)) or 0

    def download_file(self, extension: str) -> Path:
        """Where the original photo with ``extension`` is saved."""
        return Path(f"{self.path('photo_download_name')}.{extension}")

    def original_file(self) -> Path | None:
        """The original (downloaded or uploaded) photo, the newest if many."""
        pattern = glob.escape(str(self.path("photo_download_name"))) + ".*"
        files = [Path(name) for name in glob.glob(pattern)]
        return max(files, key=lambda path: path.stat().st_ctime, default=None)

    def current_file(self) -> Path | None:
        """The converted photo on the display."""
        return self.file("photo_convert_filename")

    # ----------------------------------------------------------- system, screen

    def reboot(self) -> None:
        system.reboot()

    def power_off(self) -> None:
        system.power_off()

    def restart(self) -> None:
        """Restart the ePiframe service."""
        system.restart_service()

    def power_display(self, on: bool) -> None:
        """Turn the HDMI screen on/off by the schedule (``control_display_power``)."""
        if DisplayType.is_hdmi(self.config.get("display_type")) and self._enabled(
            "control_display_power"
        ):
            self.hdmi.set(on)
