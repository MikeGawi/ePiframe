"""The nightly cleaning of an e-Paper display (``nightly_cleaning`` setting)."""

from datetime import date, datetime, timedelta

from epiframe.config import paths
from epiframe.core.logs import get_logger
from epiframe.core.schedule import parse_clock
from epiframe.display.controller import StateFile
from epiframe.service.frame import Frame

# the cleaning starts this long after its time at most (a frame turned on later, or
# a clock corrected from the internet, doesn't flash in the middle of the day)
LATE = timedelta(hours=1)

log = get_logger("service")


class NightlyCleaning:
    """Asks ``frame`` to clean its display once a day."""

    def __init__(self, frame: Frame) -> None:
        self.frame = frame
        self._asked: date | None = None  # the last day

    def check(self, now: datetime | None = None) -> None:
        """Ask for the cleaning if its time (a local one) has come."""
        self.frame.refresh()
        now = now or datetime.now()
        if self.due(now):
            self._asked = now.date()
            log.info("Nightly cleaning of the display")
            self.frame.clean()

    def due(self, now: datetime) -> bool:
        config = self.frame.config
        if not (config.getint("nightly_cleaning") and self.frame.epaper):
            return False
        start = datetime.combine(now, parse_clock(config.get("nightly_cleaning_time")))
        if self._asked == now.date() or not start <= now < start + LATE:
            return False
        # cleaned already, then the service was restarted
        cleaned = StateFile(paths.DISPLAY_STATE_FILE).read().cleaned
        return cleaned < start.timestamp()
