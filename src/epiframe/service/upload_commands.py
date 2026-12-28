"""The uploaded photos: the answer to an upload and the ``queue`` command.

The photos uploaded with the bot, the WebUI or the REST API wait in one queue
(:mod:`epiframe.uploads.queue`): ``/queue`` says how many wait, ``/queue clear``
drops them.
"""

from datetime import datetime
from functools import partial
from typing import Protocol

from epiframe.config.property import ValueSource
from epiframe.service.commands import Argument, Command, InvalidArgument
from epiframe.uploads.queue import Added, Options, UploadQueue
from epiframe.web.extensions import Level

SENDING = "Sending photo to display"
QUEUED = "In the queue: number {} (/next shows the next one now)"
WAKING = "Off hours: it is shown when the frame wakes"
NOT_KEPT = "Not kept in the library: the local source is off"
NONE_WAIT = "No uploaded photos wait"
WAITING = "Uploaded photos waiting: {}"
ON_FRAME = "The uploaded photo on the frame until {}"
DROPPED = "Dropped the waiting uploaded photos: {}"
CLEAR = "clear"
ONLY_CLEAR = "Expected nothing or clear"


class Frame(Protocol):
    """What the uploads need (:class:`epiframe.service.frame.Frame`)."""

    @property
    def config(self) -> ValueSource: ...

    @property
    def uploads(self) -> UploadQueue: ...

    @property
    def triggers_enabled(self) -> bool: ...

    def working(self, now: datetime | None = None) -> bool: ...


def upload_answer(frame: Frame, added: Added, options: Options) -> str:
    """What the uploader is told: shown now, or its place in the queue."""
    lines = [_where(frame, added)]
    if options.keep and not bool(frame.config.getint("use_local")):
        lines.append(NOT_KEPT)
    return "\n".join(lines)


def _where(frame: Frame, added: Added) -> str:
    if not added.at_once:
        return QUEUED.format(added.position)
    return SENDING if frame.working() or frame.triggers_enabled else WAKING


def queue(frame: Frame, argument: str) -> str:
    """How many uploads wait; ``clear``: drop them."""
    word = argument.strip().lower()
    if word == CLEAR:
        return DROPPED.format(frame.uploads.clear())
    if word:
        raise InvalidArgument(ONLY_CLEAR)
    waiting = len(frame.uploads.waiting())
    lines = [WAITING.format(waiting) if waiting else NONE_WAIT]
    until = frame.uploads.shown_until()
    if until is not None:
        lines.append(ON_FRAME.format(until.strftime("%Y-%m-%d %H:%M")))
    return "\n".join(lines)


def upload_commands(frame: Frame) -> list[Command]:
    return [
        Command(
            "queue",
            "How many uploaded photos wait to be shown (# = clear: drop them)",
            Level.CONTROL,
            partial(queue, frame),
            argument=Argument("clear", "clear to drop the waiting photos", text=True),
        ),
    ]
