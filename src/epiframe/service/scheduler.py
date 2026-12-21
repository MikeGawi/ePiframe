"""When the service changes the photo.

:class:`PhotoScheduler` runs in its own thread of the service. It wakes up when
the photo is due (:mod:`epiframe.service.timetable`: a slide interval, times the
display time multiplier of the photo, after the last change, or at one of the
``change_times``) and every
:data:`CHECK` seconds: so it notices changed settings and a corrected clock, and
switches the HDMI screen with the working hours. After a start the photo of the
previous run stays until it is due.

Photo change requests (:class:`~epiframe.service.frame.Trigger`) from the WebUI,
the bot or the API come from other threads; they only wake the scheduler, so the
photo changes are always run by its thread, one at a time (1.x ran them in the
caller's thread). A request that comes while a photo change runs waits for it and
runs right after it (1.x stopped the running one; several requests count as one).
The overlays again (:attr:`~epiframe.service.frame.Trigger.OVERLAYS`, a plugin's
picture changed) never replace a photo change, nor move the next one; they are put
on the photo only within the working hours (a photo change puts them on anyway).

Care for the display (:class:`~epiframe.service.frame.Care`) runs in the same
thread, so it never meets a photo change; it doesn't move the next one.

Temporary content (:mod:`epiframe.temporary.model`: a message, an image from an
address) is shown at once (out of the working hours only if triggers are
allowed); the scheduled photo changes and the overlays wait while it lasts. At
its end the same photo comes back with fresh overlays, or the next one when its
time has passed meanwhile. A photo asked for ends it at once.

The first picture of a new frame with the WebUI on is the welcome screen, also
shown when there are no photos (:mod:`epiframe.service.welcome`).
"""

import threading
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from epiframe.core.logs import get_logger
from epiframe.service.frame import Care, Frame, Request, Trigger, Wake, timestamp_text
from epiframe.service.published import publish
from epiframe.service.welcome import WelcomeScreen
from epiframe.temporary.model import Content

INITIAL_DELAY = 10  # seconds after the start until the first photo change
CHECK = 60  # seconds between the checks, also until the next try after an error
POWER_OFF_WAIT = 300  # seconds without photo changes for a frame that powers off
SLEEP_NOTICE_EVERY = 10  # "Off hours" is logged once every 10 checks

PREFIX = "--------ePiframe Service: "
TRIGGERED = PREFIX + "Activity triggered"
STARTING = PREFIX + "Starting ePiframe script"
SLEEPING = PREFIX + "Off hours - sleeping"
RESUMED = PREFIX + "The photo on the display stays until its time"
NEXT = PREFIX + "Next update scheduled at {}"
ON_HOLD = PREFIX + "The photo is on hold until it is resumed"
NO_NEXT = PREFIX + "No next update scheduled (check start_times and change_times)"
OVERLAYS = PREFIX + "Putting the overlays on the photo again"
TEMPORARY = PREFIX + "Showing the {} until {}"
TEMPORARY_ENDED = PREFIX + "The {} has ended"
TEMPORARY_OFF_HOURS = PREFIX + "The {} isn't shown: off hours (allow_triggers is off)"

log = get_logger("service")

# changes the photo; returns whether the new one is shown
StartRefresh = Callable[[Sequence[str]], bool]
# cares for the display; returns whether the frame powers off now
TakeCare = Callable[[Care], bool]


def _now() -> datetime:
    return datetime.now().astimezone()


class PhotoScheduler:
    """Changes the photo of ``frame`` with ``start_refresh(arguments)``.

    Without ``scheduled`` (the service runs only the WebUI or the bot) only
    the triggers change the photo.
    """

    def __init__(
        self,
        frame: Frame,
        start_refresh: StartRefresh,
        take_care: TakeCare,
        *,
        scheduled: bool = True,
    ) -> None:
        self.frame = frame
        self.start_refresh = start_refresh
        self.take_care = take_care
        self.scheduled = scheduled
        self.welcome = WelcomeScreen(frame)
        self._wake = threading.Condition()
        self._trigger: Trigger | None = None
        self._care: Care | None = None
        self._check = False  # the timetable changed
        self._stopped = False
        self._sleep_checks = 0
        # the photo of the previous run may be missing on the (HDMI) screen
        self._show_again = False
        self._asleep = False  # the screen is off for the off hours
        self._lit_until = 0.0  # monotonic: a photo asked for in the off hours

    # ----------------------------------------------------- from other threads

    def trigger(self, trigger: Request) -> None:
        """Change the photo, care for the display or check the timetable now (the
        frame's ``on_trigger``)."""
        if trigger not in (Wake.CHECK, Trigger.OVERLAYS):
            log.info(TRIGGERED)
        with self._wake:
            if isinstance(trigger, Wake):
                self._check = True
            elif isinstance(trigger, Trigger):
                self._trigger = _stronger(self._trigger, trigger)
            elif self._care is not Care.STORAGE:  # nothing replaces a power off
                self._care = trigger
            self._wake.notify()

    def stop(self) -> None:
        with self._wake:
            self._stopped = True
            self._wake.notify()

    # ------------------------------------------------------ scheduler thread

    def run(self) -> None:
        """Wait for the next photo change or a trigger until :meth:`stop`."""
        self.begin()
        while True:
            stopped, trigger = self.wait(self.pause())
            if stopped:
                return
            self.turn(trigger)

    def begin(self, now: datetime | None = None) -> None:
        """Go on with the photo of the previous run, or plan the first change."""
        now = now or _now()
        if self.scheduled:
            self._show_again = self.frame.restore()
            self.frame.timetable.wait(now, timedelta(seconds=INITIAL_DELAY))
        self.announce(now)
        if self._show_again:
            log.info(RESUMED)
            self.log_next()

    def pause(self, now: datetime | None = None) -> float | None:
        """Seconds until the next check (``None``: only a trigger wakes it up)."""
        if not self.scheduled:
            return None
        content = self.frame.temporary
        # the scheduled change waits for the end of the temporary content
        following = content.until if content else self.frame.next_update
        if following is None:
            return CHECK
        seconds = (following - (now or _now())).total_seconds()
        return min(max(seconds, 0), CHECK)

    def turn(self, trigger: Trigger | None) -> None:
        """Do what the scheduler woke up for. A photo asked for comes first, the
        care for the display then has the next turn."""
        if trigger is None and self.care():
            return
        self.safe_task(trigger)

    def care(self) -> bool:
        """Care for the display if it was asked for; return whether it was."""
        with self._wake:
            care, self._care = self._care, None
        if care is None:
            return False
        try:
            powers_off = self.take_care(care)
        except Exception as error:  # e.g. the configuration got broken
            log.error(f"Error cleaning the display: {error}")
            return True
        if powers_off:  # no photo on the white panel until the power is off
            self.frame.timetable.forget()
            with self._wake:
                self._wake.wait_for(lambda: self._stopped, POWER_OFF_WAIT)
                self._trigger = self._care = None
        return True

    def announce(self, now: datetime | None = None) -> None:
        """Set and publish the next photo change (none without the schedule) for
        the WebUI and ``epiframe status``."""
        if self.scheduled:
            self.frame.schedule_next(now)
        publish(self.frame.next_update, held=self.frame.held)

    def wait(self, timeout: float | None) -> tuple[bool, Trigger | None]:
        """Wait ``timeout`` seconds (``None``: no limit) for a trigger or the stop."""
        with self._wake:
            self._wake.wait_for(lambda: self._stopped or self._asked(), timeout)
            trigger, self._trigger = self._trigger, None
            self._check = False
            return self._stopped, trigger

    def _asked(self) -> bool:
        return self._check or bool(self._trigger or self._care)

    def safe_task(self, trigger: Trigger | None = None) -> None:
        try:
            self.task(trigger)
        except Exception as error:  # e.g. the configuration got broken
            log.error(f"Error changing the photo: {error}")
            # both: the time of the next change may be the error
            self.frame.next_update = None
            self.frame.timetable.wait(_now(), timedelta(seconds=CHECK))

    def task(self, trigger: Trigger | None = None, now: datetime | None = None) -> None:
        """Change the photo if it is time to (or for a ``trigger``)."""
        self.frame.refresh()
        now = now or _now()
        self.announce(now)
        if not self.temporary(trigger, now):
            self.photo_task(trigger, now)

    def photo_task(self, trigger: Trigger | None, now: datetime) -> None:
        """Change the photo or put the overlays on it, if it is time to."""
        overlays = trigger is Trigger.OVERLAYS
        photo = None if overlays else trigger
        if self.frame.working(now):
            self.work_with(photo or self.due(now), overlays=overlays)
        else:
            self.rest(photo)

    # ------------------------------------------------------ temporary content

    def temporary(self, trigger: Trigger | None, now: datetime) -> bool:
        """Show the temporary content asked for, or keep or end the one on the
        display; return whether the turn is over. A photo asked for ends it
        and goes on."""
        if trigger is Trigger.TEMPORARY:
            self.show_temporary(now)
            return True
        content = self.frame.temporary
        if content is None:
            return False
        if trigger not in (None, Trigger.OVERLAYS):
            self.frame.end_temporary()
            return False
        self.temporary_turn(content, now)
        return True

    def show_temporary(self, now: datetime) -> None:
        """Show the temporary content (the photo and its time stay)."""
        content = self.frame.temporary
        if content is None or not self.may_show(content, now):
            return
        until = content.until.strftime("%Y-%m-%d %H:%M")
        log.info(TEMPORARY.format(content.kind, until))
        self._show_again = self._asleep = False
        self.frame.power_display(True)
        if not self.start_refresh(Trigger.TEMPORARY.arguments):
            self.frame.end_temporary()  # the photo stays on the display

    def may_show(self, content: Content, now: datetime) -> bool:
        """Whether ``content`` is shown now: not when it has ended, nor in the
        off hours without triggers (then it is forgotten). In the off hours
        the screen stays on until its end."""
        if not content.active(now):
            return False
        if self.frame.working(now):
            return True
        if not self.frame.triggers_enabled:
            log.info(TEMPORARY_OFF_HOURS.format(content.kind))
            self.frame.end_temporary()
            return False
        self._lit_until = time.monotonic() + (content.until - now).total_seconds()
        return True

    def temporary_turn(self, content: Content, now: datetime) -> None:
        """Keep the content while it lasts; at its end the photo again."""
        if content.active(now):
            self.keep_temporary(now)
            return
        log.info(TEMPORARY_ENDED.format(content.kind))
        self.frame.end_temporary()
        self.after_temporary(now)

    def keep_temporary(self, now: datetime) -> None:
        """The screen is on within the working hours, or for the content asked
        for in the off hours."""
        if self.frame.working(now):
            self.wake()
        elif time.monotonic() >= self._lit_until:
            self.sleep()

    def after_temporary(self, now: datetime) -> None:
        """The next photo when its time has passed, otherwise the same one."""
        if self.frame.working(now) and self.due(now):
            self.change(Trigger.NEXT_PHOTO)
        else:
            self.restore()

    def restore(self) -> None:
        """The photo again after the temporary content, with fresh overlays when
        its clean conversion is there; its time stays."""
        if self.frame.clean_photo() and self.start_refresh(Trigger.OVERLAYS.arguments):
            return
        self.take_care(Care.SHOW)

    # ---------------------------------------------------------------- photos

    def work_with(self, photo: Trigger | None, *, overlays: bool) -> None:
        """Within the working hours: a photo change puts the overlays on too."""
        self.work(photo)
        if overlays and photo is None:
            self.overlays()

    def overlays(self) -> None:
        """Put the overlays on the photo again; the next change stays."""
        log.info(OVERLAYS)
        self.start_refresh(Trigger.OVERLAYS.arguments)

    def due(self, now: datetime) -> Trigger | None:
        """The photo change the schedule wants now."""
        following = self.frame.next_update
        is_due = following is not None and following <= now
        if not is_due:
            return None
        return Trigger.WELCOME if self.welcome.first else Trigger.NEXT_PHOTO

    def work(self, trigger: Trigger | None) -> None:
        """Within the working hours."""
        self._sleep_checks = 0
        if trigger is None:
            self.wake()
        else:
            self.change(trigger)
            self._lit_until = 0.0  # the screen goes off with the working hours

    def rest(self, trigger: Trigger | None) -> None:
        """Out of the working hours: only a trigger changes the photo, if
        allowed; it stays on the screen for an interval."""
        if trigger is not None and self.frame.triggers_enabled:
            self._sleep_checks = 0
            self.change(trigger)
            self._lit_until = time.monotonic() + self.frame.slide_interval
        elif time.monotonic() >= self._lit_until:
            self.sleep()

    def change(self, trigger: Trigger) -> None:
        """Change the photo; a failed change is tried again an interval later
        (or after a restart)."""
        log.info(STARTING)
        self._show_again = self._asleep = False
        self.frame.power_display(True)
        if self.start_refresh(trigger.arguments):
            self.shown(trigger)
        elif self.welcome.instead and self.start_refresh(Trigger.WELCOME.arguments):
            self.shown(Trigger.WELCOME)
        else:
            self.frame.multiplier.remove()  # of the photo that had to go
            interval = timedelta(seconds=self.frame.slide_interval)
            self.frame.timetable.wait(_now(), interval)
        self.announce()
        self.log_next()

    def shown(self, trigger: Trigger) -> None:
        self.frame.timetable.photo_changed(_now())
        self.welcome.shown(trigger is Trigger.WELCOME)

    def wake(self) -> None:
        """Within the working hours, the photo stays: the screen is on (switched
        only once: ``display off`` is respected) and shows it."""
        if self._asleep:
            self._asleep = False
            self.frame.power_display(True)
        if self._show_again:
            self._show_again = False
            if not self.frame.epaper:
                self.take_care(Care.SHOW)

    def sleep(self) -> None:
        self._asleep = True
        self.frame.power_display(False)
        if self._sleep_checks == 0:
            log.info(SLEEPING)
        self._sleep_checks = (self._sleep_checks + 1) % SLEEP_NOTICE_EVERY

    def log_next(self) -> None:
        when = self.frame.next_update
        never = ON_HOLD if self.frame.held else NO_NEXT
        log.info(NEXT.format(timestamp_text(when)) if when else never)


def _stronger(waiting: Trigger | None, new: Trigger) -> Trigger:
    """The request to keep of two: the overlays never replace a photo change."""
    if new is Trigger.OVERLAYS and waiting is not None:
        return waiting
    return new
