"""How long the steps of a photo change take.

The update logs them in one line (``Times: getting 2.1 s, conversion 7.3 s``). The
service reads that line from the output of its update process, adds the time of the
display and keeps them in the statistics.
"""

import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum

from epiframe.core.logs import get_logger

PREFIX = "Times: "

log = get_logger("update")


class Step(StrEnum):
    GETTING = "getting"  # syncing the sources, picking and getting the photo
    CONVERSION = "conversion"  # ImageMagick, plugins, the weather stamp


STEP_TIME = re.compile(rf"({'|'.join(Step)}) (\d+\.\d) s")


class StepTimes:
    """Measures the steps of one photo change."""

    def __init__(self) -> None:
        self.seconds: dict[Step, float] = {}

    @contextmanager
    def measure(self, step: Step) -> Iterator[None]:
        """Time ``step``; one that fails has no time."""
        started = time.monotonic()
        yield
        self.seconds[step] = time.monotonic() - started

    def log(self) -> None:
        steps = (f"{step} {seconds:.1f} s" for step, seconds in self.seconds.items())
        log.info(PREFIX + ", ".join(steps))


def read_times(message: str) -> dict[str, float]:
    """The times in a ``message`` of the log, empty if it is another message."""
    if not message.startswith(PREFIX):
        return {}
    return {step: float(seconds) for step, seconds in STEP_TIME.findall(message)}
