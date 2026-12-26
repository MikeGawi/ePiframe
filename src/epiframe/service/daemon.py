"""The ePiframe service (``epiframe service``).

It runs in the foreground (systemd ``Type=notify``, or a terminal for tests) and
stops cleanly on SIGTERM or Ctrl+C. Its threads:

- the photo scheduler (:mod:`epiframe.service.scheduler`), which runs
  an update (``epiframe prepare``) for every photo change
  (:mod:`epiframe.service.refresh`); the service shows the prepared photo
  (:mod:`epiframe.display.controller`: the service owns the display, the update
  process never touches it). Every display change runs in a short-lived process
  (:mod:`epiframe.display.process`), so the service doesn't keep the GPIO lines
  of the display between refreshes. The frame is busy (``Frame.changing``, also
  published for ``epiframe status``) from the start of the update until the
  display shows the photo;
- the WebUI / REST API server and the statistics recorder;
- the Telegram bot;
- the nightly cleaning of an e-Paper display (:mod:`epiframe.service.cleaning`);
- the buttons on the frame (:mod:`epiframe.buttons.watcher`);
- the MQTT client for Home Assistant (:mod:`epiframe.mqtt.client`);
- the internet connection check (every minute): it logs the changes, shows the
  offline status icon (if enabled) and restarts the Wi-Fi of a frame that lost
  its connection (:mod:`epiframe.service.recovery`);
- the background indexing: when a full scan of the local folder or a full
  listing of Google Drive is due, it runs ``epiframe index`` at a low priority
  (photo changes meanwhile use the photos indexed so far); the job has no time
  limit but is stopped when it logs no progress for :data:`INDEX_IDLE` seconds,
  and resumes (local folder) or starts over (Drive) later;
- the background prefetch (:mod:`epiframe.update.prefetch`): after every photo
  change, when the internet is back and every :data:`PREFETCH_CHECK` seconds
  while the queue isn't full it runs ``epiframe prefetch`` at a low priority (the
  next photos fetched ahead, so the photo changes go on without the internet);
- the refresh of the plugins with a schedule and of the weather stamp, which puts
  the changed overlays on the photo (:mod:`epiframe.service.overlays`);
- the service threads of the plugins (``Plugin.service_thread``);
- the systemd watchdog (:mod:`epiframe.service.watchdog`, when the unit asks
  for it): it tells systemd that the service is alive only while :meth:`Service.health`
  finds its threads running and no photo change hanging past its time limits,
  so systemd restarts a service that stopped working.

The whole service (not ``epiframe service web`` / ``telegram``) finds an unclean
stop of its last run when it starts (:mod:`epiframe.service.unclean`: a power
cut, a hang, a crash): it logs a warning, shows it in the status bar of the WebUI
and checks its databases.

The notifications (:mod:`epiframe.notify`, Telegram messages and webhooks): failed
photo changes, failed background indexing, an unclean stop and what
:class:`~epiframe.notify.conditions.Conditions` finds; the internet connection check
sends them while the frame is online.

The status icons (:mod:`epiframe.display.icons`): busy while an update runs,
error after a failed one (until a photo is shown), offline while the internet
connection check fails.

The WebUI, statistics and bot threads check the configuration every minute: they
start once enabled, and a failed start (e.g. the port is taken) is tried again a
minute later. ``epiframe service web`` / ``telegram`` runs only the WebUI or
the bot (photo changes then only on request).

1.x was a forking daemon with a fixed ``/tmp`` PID file that killed every other
``ePiframe_service.py`` process on the machine when it started.
"""

import faulthandler
import select
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

from epiframe.bot.telegram import TelegramBot
from epiframe.config import paths
from epiframe.config.property import ConfigError
from epiframe.core import updater
from epiframe.core.logs import get_logger, setup_logging
from epiframe.core.network import (
    CONNECTIVITY_TIMEOUT,
    CONNECTIVITY_URL,
    check_internet,
)
from epiframe.core.releases import ReleaseCheck
from epiframe.display.icons import Icon
from epiframe.display.process import (
    ICON_TIMEOUT,
    PHOTO_TIME_LIMIT,
    DisplayProcess,
    PhotoDisplay,
)
from epiframe.notify.conditions import Conditions
from epiframe.notify.message import State
from epiframe.notify.notifier import UNCLEAN_STOP, Kind, Notifier
from epiframe.photos.index import PhotoIndex
from epiframe.plugins.base import Plugin
from epiframe.plugins.problems import ProblemStore
from epiframe.service import failed_update, unclean
from epiframe.service.cleaning import NightlyCleaning
from epiframe.service.frame import Care, Frame, Request, Trigger
from epiframe.service.health import Health
from epiframe.service.overlays import OverlayRefresh
from epiframe.service.published import publish
from epiframe.service.recovery import NetworkRecovery, RecoverySettings
from epiframe.service.refresh import OUTPUT_WAIT, STOP_GRACE, Refresher
from epiframe.service.scheduler import PREFIX, PhotoScheduler
from epiframe.service.watchdog import (
    READY,
    STOPPING,
    Watchdog,
    notify,
    watchdog_interval,
)
from epiframe.stats.metrics import SAMPLE_INTERVAL, Sample, Sampler, photo_sample
from epiframe.stats.recorder import Recorder
from epiframe.stats.store import MetricsStore
from epiframe.update.sources import BACKGROUND_INDEX_ENV, Sources, drive_source
from epiframe.version import VERSION
from epiframe.web.app import WebUI

RETRY = 60  # seconds between the checks / start attempts of the WebUI and the bot
WEB_POLL = 0.5  # seconds: how fast the WebUI server notices the stop
STOP_TIMEOUT = 10  # seconds to wait for the threads when stopping
NETWORK_CHECK = 60  # seconds between the internet connection checks
NETWORK_TIMEOUT = CONNECTIVITY_TIMEOUT
NETWORK_URL = CONNECTIVITY_URL
INDEX_CHECK = 60  # seconds between the checks for a due full scan
RELEASE_CHECK = 3600  # seconds between the looks whether a release check is due
INDEX_RETRY = 600  # seconds after a failed background indexing
INDEX_IDLE = 600  # seconds without progress (a log line) that stop it
INDEX_NICE = 19  # its priority: the lowest
PREFETCH_CHECK = 600  # seconds between the looks at the queue (also woken up)
PREFETCH_IDLE = 600  # seconds without a log line that stop a prefetch
# seconds a photo change may take on top of the slide interval (the time limit of
# the update) before the watchdog calls the service unhealthy: stopping the update,
# then the display processes (busy icon, the photo with its second attempt, error
# icon), each stopped after its own time limit, and a margin
UPDATE_EXTRA = STOP_GRACE + OUTPUT_WAIT + 2 * ICON_TIMEOUT + PHOTO_TIME_LIMIT + 300
# seconds the care for the panel may take: its attempts, the error icon, a margin
CARE_LIMIT = PHOTO_TIME_LIMIT + ICON_TIMEOUT + 300
# the threads that run until the stop: one that ends is a bug (plugin threads may end)
ESSENTIAL_THREADS = (
    "scheduler",
    "indexer",
    "prefetch",
    "stats",
    "web",
    "telegram",
    "mqtt",
    "buttons",
    "cleaning",
    "network",
)

STARTED = PREFIX + "STARTED"
STOPPED = PREFIX + "STOPPED"
WEB_START = PREFIX + "Starting ePiframe WebUI server"
BOT_START = PREFIX + "Starting Telegram Bot"
BUTTONS_START = PREFIX + "Watching the buttons"
MQTT_START = PREFIX + "Starting the MQTT client for Home Assistant"
STORED = PREFIX + "The display is clear, powering off"
OFFLINE = "No internet connection!"
ONLINE = "The internet connection is back"

log = get_logger("service")

FrameFactory = Callable[..., Frame]


@dataclass(frozen=True)
class Parts:
    """What the service runs."""

    schedule: bool = True  # photo changes by the schedule
    web: bool = True  # WebUI, REST API and statistics
    telegram: bool = True
    home_assistant: bool = True
    buttons: bool = True


PARTS = {
    None: Parts(),
    "web": Parts(schedule=False, telegram=False, home_assistant=False, buttons=False),
    "telegram": Parts(schedule=False, web=False, home_assistant=False, buttons=False),
}


class Service:
    """The service for the configuration in ``config_file``."""

    def __init__(
        self,
        parts: Parts = PARTS[None],
        config_file: str | Path | None = None,
        *,
        refresher: Refresher | None = None,
        display: PhotoDisplay | None = None,
        frame_factory: FrameFactory = Frame,
    ) -> None:
        self.parts = parts
        self.stopping = threading.Event()
        self.frame = frame_factory(
            self.trigger, paths.CONFIG_FILE if config_file is None else config_file
        )
        # its photo changes leave full scans to the background indexing
        self.refresher = refresher or Refresher(environment={BACKGROUND_INDEX_ENV: "1"})
        self.indexer = Refresher(name="Background photo indexing")
        self.prefetcher = Refresher(name="Background photo prefetch")
        self.prefetch_wanted = threading.Event()  # wakes the prefetch up
        self.display = display or DisplayProcess(lambda: self.frame.config)
        self.scheduler = PhotoScheduler(
            self.frame, self.start_update, self.take_care, scheduled=parts.schedule
        )
        self.threads: list[threading.Thread] = []
        self.bot: TelegramBot | None = None
        self.online: bool | None = None  # unknown until checked
        self.offline_icon: bool | None = None  # unknown until shown or hidden
        self.recovery = NetworkRecovery(self.stopping.wait)
        self.releases = ReleaseCheck()
        self.notifier = Notifier(self.frame)
        self.conditions = Conditions(self.frame, self.notifier)
        self.update_went_back = False  # told at the start: not told again
        # the times of the last photo change, until the next statistics sample
        self.photo_times: deque[Sample] = deque(maxlen=1)
        self.update_started = time.monotonic()
        # monotonic time by which the running photo change should end
        self.update_deadline: float | None = None

    def trigger(self, trigger: Request) -> None:
        self.scheduler.trigger(trigger)

    # ------------------------------------------------------------ photo change

    def publish(self, *, busy: bool = False) -> None:
        """Tell ``epiframe status`` the state of the frame."""
        publish(self.frame.next_update, busy=busy, held=self.frame.held)

    def start_update(self, arguments: Sequence[str]) -> bool:
        """Run the update (``epiframe prepare``) with ``arguments`` and show the
        photo; return whether it is shown. An update that hangs is stopped after
        the slide interval."""
        interval = self.frame.slide_interval
        self.update_started = time.monotonic()
        self.update_deadline = self.update_started + interval + UPDATE_EXTRA
        # busy for the WebUI, the bot and epiframe status until the display shows it
        with self.frame.changing():
            self.publish(busy=True)
            try:
                overlays = tuple(arguments) == Trigger.OVERLAYS.arguments
                temporary = tuple(arguments) == Trigger.TEMPORARY.arguments
                if not overlays:  # ~1 s, no icon
                    self.icons(on=(Icon.BUSY,))
                code = self.refresher.run(arguments, interval)
                return self.updated(code, overlays=overlays, temporary=temporary)
            finally:
                self.update_deadline = None
                self.publish()

    def take_care(self, care: Care) -> bool:
        """Show the photo again, clean the e-Paper panel, or leave it white and
        power off the frame; return whether the power goes off. Without a clean
        panel it stays on."""
        self.update_deadline = time.monotonic() + CARE_LIMIT
        with self.frame.changing():
            self.publish(busy=True)
            try:
                self.care(care)
            except Exception as error:  # a vendor driver must not end the service
                log.error(f"Error cleaning the display: {error}")
                self.failed(f"cleaning the display: {error}")
                return False
            finally:
                self.update_deadline = None
                self.publish()
        if care is not Care.STORAGE:
            return False
        log.info(STORED)
        self.frame.power_off()
        return True

    def care(self, care: Care) -> None:
        photo = self.frame.shown_file()
        if care is Care.CLEAN:
            self.display.clean(photo)
        elif care is Care.STORAGE:
            self.display.clear()
        elif photo is not None:
            self.display.show(photo)

    def updated(
        self, code: int | None, *, overlays: bool = False, temporary: bool = False
    ) -> bool:
        """Show the photo prepared by the update that ended with exit ``code``
        (``overlays``: only its overlays changed; ``temporary``: the picture of
        the temporary content instead); return whether it is shown."""
        if code != 0:
            self.failed(
                self.refresher.problem
            )  # not started, failed or stopped (logged)
            return False
        photo = self._prepared(temporary=temporary)
        if photo is None:
            log.error("Error sending photo to display: no converted photo!")
            self.failed("no converted photo")
            return False
        started = time.monotonic()
        try:
            # ends the busy icon and the error
            self.display.show(photo, overlays=overlays)
        except Exception as error:  # a vendor driver must not end the service
            log.error(f"Error sending photo to display: {error}")
            self.failed(f"the display: {error}")
            return False
        # the temporary content logs no times: not a photo change
        self.measured(time.monotonic() - started)
        self.notifier.resolved(Kind.PHOTO)
        return True

    def _prepared(self, *, temporary: bool) -> Path | None:
        if temporary:
            return self.frame.temporary_picture()
        return self.frame.current_file()

    def measured(self, display: float) -> None:
        """Keep the times of the finished photo change, with the seconds of the
        ``display``, for the statistics and the notifications (not for a
        calibration pattern)."""
        times = self.refresher.times
        if times:
            self.prefetch_wanted.set()  # a new photo: the queue has room for one more
            total = time.monotonic() - self.update_started
            self.photo_times.append(photo_sample(times, display, total))
            self.conditions.photo_shown()
            self.notifier.photo_shown()

    def failed(self, problem: str) -> None:
        self.icons(on=(Icon.ERROR,), off=(Icon.BUSY,))
        self.notifier.problem(Kind.PHOTO, problem)

    def icons(self, on: Sequence[Icon] = (), off: Sequence[Icon] = ()) -> None:
        """Turn status icons on and off (errors are only logged)."""
        try:
            self.display.change_icons(on, off)
        except Exception as error:
            log.error(f"Error showing the status icons: {error}")

    # ----------------------------------------------------------- start / stop

    def run(self) -> None:
        """Start the threads and wait until :meth:`stop`."""
        self.start()
        self.stopping.wait()
        self.shutdown()

    def start(self) -> None:
        log.info(STARTED)
        self.check_last_stop()
        ProblemStore().keep({plugin.folder for plugin in self.frame.plugins.enabled()})
        self._spawn("scheduler", self.scheduler.run)
        # also with the WebUI or the bot only: they trigger photo changes too
        self._spawn("indexer", self.run_indexing)
        self._spawn("prefetch", self.run_prefetch)
        self._start_surfaces()
        if self.parts.schedule:
            cleaning = NightlyCleaning(self.frame)
            self._spawn(
                "cleaning", lambda: self._repeat(cleaning.check, "nightly cleaning")
            )
            self._spawn("overlays", OverlayRefresh(self.frame, self.stopping).run)
        self._spawn("network", self.watch_network)
        self._spawn("releases", self.watch_releases)
        for plugin in self.frame.plugins.with_hook("service_thread"):
            self._spawn(f"plugin {plugin.folder}", self._plugin_target(plugin))
        notify(READY)
        interval = watchdog_interval()
        if interval is not None:
            watchdog = Watchdog(interval, self.health, self.stopping)
            self._spawn("watchdog", watchdog.run)

    def _start_surfaces(self) -> None:
        """Start what controls the frame (the parts of this service)."""
        if self.parts.web:
            self._spawn("stats", self.record_stats)
            self._spawn("web", lambda: self._repeat(self.serve_web, "WebUI"))
        if self.parts.telegram:
            self._spawn("telegram", lambda: self._repeat(self.run_bot, "Telegram Bot"))
        if self.parts.home_assistant:
            self._spawn("mqtt", lambda: self._repeat(self.serve_mqtt, "Home Assistant"))
        if self.parts.buttons:
            self._spawn("buttons", lambda: self._repeat(self.run_buttons, "buttons"))

    def health(self, now: float | None = None) -> str | None:
        """``None`` if the service works, otherwise what is wrong."""
        if self.stopping.is_set():
            return None
        stopped = self._stopped_threads()
        if stopped:
            return f"the {stopped[0]} thread stopped"
        return "a photo change runs past its time limit" if self._late(now) else None

    def _late(self, now: float | None) -> bool:
        """Whether the running photo change should have ended before ``now``."""
        deadline = self.update_deadline
        return deadline is not None and (now or time.monotonic()) > deadline

    def _stopped_threads(self) -> list[str]:
        """The names of the essential threads that are not running."""
        return [
            thread.name
            for thread in self.threads
            if thread.name in ESSENTIAL_THREADS and not thread.is_alive()
        ]

    def stop(self) -> None:
        """Ask the service to stop (safe in a signal handler)."""
        self.stopping.set()

    def shutdown(self) -> None:
        """Stop the threads; wait :data:`STOP_TIMEOUT` seconds at most."""
        self.stopping.set()
        notify(STOPPING)
        self.scheduler.stop()
        self.refresher.stop()  # the scheduler may wait for it
        self.indexer.stop()
        self.prefetcher.stop()
        self.prefetch_wanted.set()
        if self.bot is not None:
            self.bot.stop()
        running = self._join()
        if running:
            log.warning(f"Threads still running when stopping: {', '.join(running)}")
        self._safe_marker(unclean.stopped)
        log.info(STOPPED)

    def check_last_stop(self) -> None:
        """Mark the start; after an unclean stop check the databases; tell about
        an update that failed."""
        self._safe_marker(self._check_last_stop)
        self._safe_marker(self._check_failed_update)

    def _safe_marker(self, action: Callable[[], object]) -> None:
        """Run ``action`` on the marker (the whole service only); errors are
        logged."""
        if self.parts != PARTS[None]:
            return
        try:
            action()
        except Exception as error:  # never stops the service
            log.error(f"Error checking the stops of the service! {error}")

    def _check_failed_update(self) -> None:
        failed = failed_update.take()
        if failed is not None:
            self.update_went_back = True
            log.warning(f"Warning! {failed.sentence()}")
            self.notifier.event(
                "update_failed", failed.text(), State.PROBLEM, detail=failed.failed
            )

    def _check_last_stop(self) -> None:
        if unclean.started() is not None:
            self.notifier.event("unclean_stop", UNCLEAN_STOP, State.PROBLEM)
            config = self.frame.config
            unclean.check_databases(
                (config.get("photo_db_file"), self.frame.stats_file)
            )

    def _join(self) -> list[str]:
        """Wait for the threads; return the names of those still running."""
        deadline = time.monotonic() + STOP_TIMEOUT
        for thread in self.threads:
            thread.join(max(deadline - time.monotonic(), 0))
        return [thread.name for thread in self.threads if thread.is_alive()]

    def _spawn(self, name: str, target: Callable[[], None]) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        self.threads.append(thread)
        thread.start()

    def _repeat(self, body: Callable[[], None], what: str) -> None:
        """Run ``body`` every :data:`RETRY` seconds until the stop."""
        while not self.stopping.is_set():
            try:
                body()
            except Exception as error:
                log.error(f"Error configuring {what}! {error}")
            self.stopping.wait(RETRY)

    # ---------------------------------------------------------------- threads

    def serve_web(self) -> None:
        """Serve the WebUI (if enabled) until the stop."""
        self.frame.refresh()
        if not self.frame.web_enabled:
            return
        log.info(WEB_START)
        servers = WebUI(self.frame).servers()
        try:
            while not self.stopping.is_set():
                ready, _, _ = select.select(servers, [], [], WEB_POLL)
                for server in ready:
                    server.handle_request()  # ready: it doesn't wait
        finally:
            for server in servers:
                server.server_close()

    def run_bot(self) -> None:
        """Run the Telegram bot (if enabled) until the stop."""
        self.frame.refresh()
        if not self.frame.telegram_enabled:
            return
        log.info(BOT_START)
        self.bot = TelegramBot(self.frame)
        if not self.stopping.is_set():
            self.bot.start()

    def serve_mqtt(self) -> None:
        """Show the frame in Home Assistant (if enabled) until the stop or a
        change of its settings."""
        self.frame.refresh()
        if not self.frame.mqtt_enabled:
            return
        # loaded only when it is used: it takes a few MB of the memory of a Pi Zero
        from epiframe.mqtt.client import HomeAssistant  # noqa: PLC0415

        log.info(MQTT_START)
        HomeAssistant(self.frame, self.stopping, health=self.frame_health).run()

    def frame_health(self) -> Health:
        """The internet connection and the problems, for Home Assistant."""
        return Health(self.online, self.notifier.problems())

    def run_buttons(self) -> None:
        """Run the commands of the buttons on the frame (if enabled) until the
        stop or a change of their settings."""
        self.frame.refresh()
        if not self.frame.buttons_enabled:
            return
        from epiframe.buttons.watcher import FrameButtons  # noqa: PLC0415 - if used

        log.info(BUTTONS_START)
        FrameButtons(self.frame, self.stopping).run()

    def watch_network(self) -> None:
        """Check the internet connection every :data:`NETWORK_CHECK` seconds
        until the stop."""
        while not self.stopping.is_set():
            try:
                self.check_network()
            except Exception as error:
                log.error(f"Error checking the internet connection! {error}")
            self.stopping.wait(NETWORK_CHECK)

    def check_network(self) -> None:
        """Log the connection changes, show the offline icon and let the network
        recovery act."""
        self.frame.refresh()
        error = check_internet(NETWORK_URL, NETWORK_TIMEOUT)
        online = error is None
        if online != self.online:
            if not online:
                log.warning(f"{OFFLINE} {error}")
            elif self.online is not None:  # not on the first check
                log.info(ONLINE)
                self.prefetch_wanted.set()
            self.online = online
        self.show_offline_icon()
        config = self.frame.config
        settings = RecoverySettings(
            enabled=bool(config.getint("network_recovery")),
            minutes=config.getint("network_recovery_after"),
            reboot=bool(config.getint("network_reboot")),
        )
        self.recovery.check(online, settings)
        self.notify(online)

    def notify(self, online: bool) -> None:
        """Look for something to notify about and, while ``online``, send the
        waiting notifications (errors are only logged)."""
        self._safe_notifications(self.check_update)
        self._safe_notifications(lambda: self.conditions.check(online))
        if online:
            self._safe_notifications(self.notifier.flush)

    def check_update(self) -> None:
        """Tell the result of an update the frame started, once it has ended."""
        result = updater.result()
        if result is None:
            return
        log.info(result.text)
        if result.updated:
            self.notifier.event("updated", result.text, detail=VERSION)
        elif not self.update_went_back:  # its failure was told already
            self.notifier.event("update_not_done", result.text, State.PROBLEM)

    @staticmethod
    def _safe_notifications(action: Callable[[], None]) -> None:
        try:
            action()
        except Exception as error:
            log.error(f"Error with the notifications! {error}")

    def watch_releases(self) -> None:
        """Check for a new ePiframe release once a day (``check_new_version``)
        until the stop."""
        while not self.stopping.is_set():
            try:
                self.frame.refresh()
                if self.frame.config.getint("check_new_version"):
                    self.releases.run()
            except Exception as error:
                log.error(f"Error checking for a new ePiframe version! {error}")
            self.stopping.wait(RELEASE_CHECK)

    def show_offline_icon(self) -> None:
        """Turn the offline icon on or off when the connection changes (if it is
        enabled)."""
        if not self.frame.config.getint(Icon.OFFLINE.setting):
            self.offline_icon = None  # shown or hidden again once enabled
            return
        offline = not self.online
        if offline == self.offline_icon:
            return
        self.offline_icon = offline
        if offline:
            self.icons(on=(Icon.OFFLINE,))
        else:
            self.icons(off=(Icon.OFFLINE,))

    def run_indexing(self) -> None:
        """Run the background indexing when a full scan is due, until the stop."""
        while not self.stopping.is_set():
            try:
                wait = self.index_photos()
            except Exception as error:
                log.error(f"Error checking the photo index! {error}")
                self.notifier.problem(Kind.INDEX, str(error))
                wait = INDEX_RETRY
            self.stopping.wait(wait)

    def index_photos(self) -> float:
        """Run ``epiframe index`` if a full scan is due; return the seconds to
        the next check."""
        self.frame.refresh()
        config = self.frame.config
        sources = Sources(config, self.frame.plugins, lambda: drive_source(config))
        with PhotoIndex(config.get("photo_db_file")) as index:
            pending = sources.pending(index)
        if not pending:
            return INDEX_CHECK
        log.info(f"Background photo indexing of: {', '.join(pending)}")
        code = self.indexer.run(["index"], idle=INDEX_IDLE, nice=INDEX_NICE)
        if code != 0:
            self.notifier.problem(Kind.INDEX, self.indexer.problem)
            return INDEX_RETRY
        self.notifier.resolved(Kind.INDEX)
        return INDEX_CHECK

    def run_prefetch(self) -> None:
        """Fill the prefetch queue when it has room, until the stop."""
        while not self.stopping.is_set():
            try:
                self.prefetch_photos()
            except Exception as error:
                log.error(f"Error checking the prefetch queue! {error}")
            self.prefetch_wanted.wait(PREFETCH_CHECK)
            self.prefetch_wanted.clear()

    def prefetch_photos(self) -> None:
        """Run ``epiframe prefetch`` while online if the queue has room (or the
        prefetch was turned off and the cache isn't empty)."""
        if self.online is False or not self._prefetch_due():
            return
        code = self.prefetcher.run(["prefetch"], idle=PREFETCH_IDLE, nice=INDEX_NICE)
        if code != 0:
            log.error(
                f"Error of the background photo prefetch: {self.prefetcher.problem}"
            )

    def _prefetch_due(self) -> bool:
        self.frame.refresh()
        config = self.frame.config
        length = config.getint("prefetch_photos")
        with PhotoIndex(config.get("photo_db_file")) as index:
            queued = len(index.queued())
            if not length:  # off: only to empty the cache
                return bool(queued or index.pooled())
        return queued < length

    def record_stats(self) -> None:
        """Take a statistics sample every :data:`SAMPLE_INTERVAL` seconds (if the
        WebUI and the statistics are enabled); write the last ones at the stop."""
        store = MetricsStore(self.frame.stats_file)
        recorder = Recorder(store, Sampler(store.path.absolute().parent))
        while not self.stopping.is_set():
            self._safe_stats(lambda: self._sample(recorder))
            self.stopping.wait(SAMPLE_INTERVAL)
        self._safe_stats(recorder.flush)

    def _sample(self, recorder: Recorder) -> None:
        self.frame.refresh()
        if self.frame.web_enabled and self.frame.stats_enabled:
            recorder.record(self.photo_times.pop() if self.photo_times else {})

    @staticmethod
    def _safe_stats(action: Callable[[], None]) -> None:
        try:
            action()
        except Exception as error:
            log.error(f"Error getting statistics! {error}")

    def _plugin_target(self, plugin: Plugin) -> Callable[[], None]:
        def target() -> None:
            try:
                plugin.service_thread(self.frame, self.stopping)
            except Exception as error:
                log.error(f"Service thread of plugin {plugin.name} failed: {error!r}")
                problem = f"Its service thread failed: {error!r}"
                ProblemStore().report(plugin, problem, by_core=True)

        return target


# --------------------------------------------------------------------- command


def handle_signals(service: Service) -> None:
    def stop(signal_number: int, frame: FrameType | None) -> None:
        service.stop()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)


def run(part: str | None = None) -> int:
    """Run the service (all of it, or the ``"web"`` / ``"telegram"`` part) until
    SIGTERM or Ctrl+C; return the exit code."""
    setup_logging()  # the console until the log file is known
    try:
        service = Service(PARTS[part])
    except ConfigError as error:
        log.error(str(error))
        return 1
    # a terminal shows the log too; under systemd only the file gets it
    setup_logging(service.frame.config.get("log_files"), console=sys.stdout.isatty())
    handle_signals(service)
    # a fatal signal (SIGABRT of the systemd watchdog, a crash of a native
    # library) writes the stack of every thread to stderr: the journal
    faulthandler.enable(all_threads=True)
    service.run()
    return 0
