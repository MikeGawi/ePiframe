"""What a notification says, the same for every channel (Telegram, webhook)."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

PHOTO_SHOWN = "photo_shown"  # only for the webhook


class State(StrEnum):
    PROBLEM = "problem"  # something started to fail
    RESOLVED = "resolved"  # it works again
    INFO = "info"


MARKS = {
    State.PROBLEM: "\N{WARNING SIGN}\N{VARIATION SELECTOR-16}",
    State.RESOLVED: "\N{WHITE HEAVY CHECK MARK}",
    State.INFO: "\N{INFORMATION SOURCE}\N{VARIATION SELECTOR-16}",
}


@dataclass(frozen=True)
class Message:
    """``event``: its kind for programs, ``text``: for people, ``detail``: the
    reason of a problem, or the value alone."""

    event: str
    state: State
    text: str
    time: datetime
    detail: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex, compare=False)

    def line(self) -> str:
        return f"{MARKS[self.state]} {self.text}"
