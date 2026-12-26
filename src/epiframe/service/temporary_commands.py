"""The commands of the temporary content: ``message`` and ``image``.

``/message Dinner is ready`` shows the text for ``message_minutes``;
``/message 30m Dinner is ready`` (or ``2h``, ``18:00``: as for ``/hold``) for
that time. ``/image <address>`` shows the image of an http(s) address for
``image_minutes``, ``/image 2m <address>`` for that time. ``/resume`` or
``/next`` ends them earlier (see :mod:`epiframe.temporary.model`). The REST API
has ``show_message`` (with the layout) and ``show_image`` too.
"""

from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Protocol

from epiframe.config.property import ValueSource
from epiframe.service.commands import (
    OK,
    Argument,
    Button,
    Command,
    InvalidArgument,
    MissingArgument,
    Refused,
)
from epiframe.service.hold import TOMORROW, hold_end
from epiframe.temporary.download import DownloadError, download_image
from epiframe.temporary.message import clean_text
from epiframe.temporary.model import MAX_TEXT, Content, Kind, Layout
from epiframe.web.extensions import Level

SHOWN = "Shown until {}"
TOO_LONG = f"The message is longer than {MAX_TEXT} characters"
NOTHING = "Nothing to show: the frame has no emoji and symbols"
OFF_HOURS = "Off hours: the frame shows nothing now (allow_triggers is off)"
LAYOUT_WORD = "Wrong layout {!r}, expected screen or strip"
BAD_TIME = "Wrong time {!r}: use e.g. 30m, 2h, 1d or 18:00"


class Frame(Protocol):
    """What the commands need (:class:`epiframe.service.frame.Frame`)."""

    @property
    def config(self) -> ValueSource: ...

    @property
    def triggers_enabled(self) -> bool: ...

    def working(self, now: datetime | None = None) -> bool: ...

    def path(self, name: str) -> Path: ...

    def show_temporary(self, content: Content) -> None: ...


def _now() -> datetime:
    return datetime.now().astimezone()


def split_time(argument: str, now: datetime) -> tuple[datetime | None, str]:
    """The end in the first word of ``argument`` (``30m``, ``2h``, ``18:00``: as
    for ``/hold``) when more follows, and the rest."""
    words = argument.split(maxsplit=1)
    if len(words) == 2:
        until = _until(words[0], now)
        if until is not None:
            return until, words[1].strip()
    return None, argument.strip()


def is_time(word: str) -> bool:
    """Whether ``word`` is a time of a message or an upload (``30m``, ``2h``,
    ``18:00``)."""
    return _until(word, _now()) is not None


def _until(word: str, now: datetime) -> datetime | None:
    if word.lower() == TOMORROW or not any(char.isdigit() for char in word):
        return None
    try:
        return hold_end(word, now)
    except (ValueError, OverflowError):
        return None


def until_of(text: str, now: datetime) -> datetime | None:
    """The end in ``text`` of the API (empty: ``None``, the default)."""
    if not text.strip():
        return None
    until = _until(text.strip(), now)
    if until is None:
        raise InvalidArgument(BAD_TIME.format(text))
    return until


def layout_of(text: str) -> Layout | None:
    """The layout in ``text`` of the API (empty: ``None``, the setting)."""
    if not text.strip():
        return None
    try:
        return Layout(text.strip().lower())
    except ValueError:
        raise InvalidArgument(LAYOUT_WORD.format(text)) from None


def show_message(
    frame: Frame,
    text: str,
    until: datetime | None = None,
    layout: Layout | None = None,
) -> str:
    """Show the message ``text`` until ``until`` (default: ``message_minutes``) in
    the ``layout`` (default: ``message_layout``)."""
    text = _checked(text)
    now = _now()
    _check_hours(frame, now)
    config = frame.config
    until = until or now + timedelta(minutes=config.getint("message_minutes"))
    layout = layout or Layout(config.get("message_layout"))
    frame.show_temporary(Content(Kind.MESSAGE, until, text, layout))
    return _shown(until)


def _checked(text: str) -> str:
    text = text.strip()
    if not text:
        raise MissingArgument("")
    if len(text) > MAX_TEXT:
        raise InvalidArgument(TOO_LONG)
    if not clean_text(text):
        raise InvalidArgument(NOTHING)
    return text


def show_image(frame: Frame, url: str, until: datetime | None = None) -> str:
    """Show the image of ``url`` until ``until`` (default: ``image_minutes``)."""
    url = url.strip()
    if not url:
        raise MissingArgument("")
    now = _now()
    _check_hours(frame, now)
    folder = frame.path("photo_convert_filename").parent
    try:
        file = download_image(url, folder)
    except DownloadError as error:
        raise InvalidArgument(str(error)) from error
    until = until or now + timedelta(minutes=frame.config.getint("image_minutes"))
    frame.show_temporary(Content(Kind.IMAGE, until, image=str(file)))
    return _shown(until)


def _check_hours(frame: Frame, now: datetime) -> None:
    if not (frame.working(now) or frame.triggers_enabled):
        raise Refused(OFF_HOURS)


def _shown(until: datetime) -> str:
    return f"{OK}\n{SHOWN.format(until.strftime('%Y-%m-%d %H:%M'))}"


def message(frame: Frame, argument: str) -> str:
    until, text = split_time(argument, _now())
    return show_message(frame, text, until)


def image(frame: Frame, argument: str) -> str:
    until, url = split_time(argument, _now())
    return show_image(frame, url, until)


def temporary_commands(frame: Frame) -> list[Command]:
    return [
        Command(
            "message",
            "Show a message on the frame (# = the text; 30m, 2h or 18:00 first: "
            "its time)",
            Level.CONTROL,
            partial(message, frame),
            argument=Argument("text", "What should the frame show?", text=True),
            button=Button("Show Message", "bi bi-chat-square-text"),
        ),
        Command(
            "image",
            "Show the image of an address (# = http(s) address; 2m first: its time)",
            Level.CONTROL,
            partial(image, frame),
            argument=Argument("address", "The address of the image?", text=True),
        ),
    ]
