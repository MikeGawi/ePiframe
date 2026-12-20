"""When the service shows the welcome screen (:mod:`epiframe.display.welcome`)
instead of a photo: as the first picture of a new frame with the WebUI on, until
the first-run setup is done, and when the first photo change fails because there
are no photos. It is shown once, and again when what it says has changed (e.g. the
network came later); the next photo replaces it.

What the screen on the display says is kept in ``paths.WELCOME_FILE``.
"""

import json
from dataclasses import asdict
from pathlib import Path

from epiframe.config import paths
from epiframe.core.files import write_text_atomic
from epiframe.core.first_setup import FirstSetup
from epiframe.core.logs import get_logger
from epiframe.display.welcome import Welcome
from epiframe.photos.index import PhotoIndex
from epiframe.service.frame import Frame

log = get_logger("service")


def photo_count(frame: Frame) -> int:
    """The number of the photos found so far."""
    path = Path(frame.config.get("photo_db_file"))
    if not path.is_file():
        return 0
    with PhotoIndex(path) as index:
        return index.count()


class WelcomeScreen:
    def __init__(self, frame: Frame) -> None:
        self.frame = frame
        self.file = Path(paths.WELCOME_FILE)

    @property
    def first(self) -> bool:
        """Whether it comes before the first photo."""
        new = self.frame.timetable.changed is None
        return new and self.frame.web_enabled and FirstSetup().pending

    @property
    def instead(self) -> bool:
        """Whether it is shown after a photo change that failed."""
        if photo_count(self.frame):
            return False
        if self.file.is_file():  # on the display: only with something new
            return self.file.read_text() != self._text()
        return self.frame.timetable.changed is None

    def _text(self) -> str:
        return json.dumps(asdict(Welcome.from_config(self.frame.config)))

    def shown(self, welcome: bool) -> None:
        """Remember what is on the display now: the welcome screen or not."""
        try:
            if welcome:
                self.file.parent.mkdir(parents=True, exist_ok=True)
                write_text_atomic(self.file, self._text())
            else:
                self.file.unlink(missing_ok=True)
        except OSError as error:  # e.g. a read-only data folder: nothing breaks
            log.warning(f"Can't save what the display shows: {error}")
