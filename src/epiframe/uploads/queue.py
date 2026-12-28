"""The queue of the uploaded photos (the Telegram bot, the WebUI, the REST API).

An upload is shown at once when the frame shows no upload and none waits; the
others wait and come one after another at the photo changes, before the photos
of the library: each for the usual time of a photo change, or for the time of
its options (``2h``, ``30m``, ``18:00``: as ``/hold``). ``/next`` goes to the next
one; ``/queue`` says how many wait (``/queue clear`` drops them). An upload with
``keep`` is also copied into the local folder (:data:`KEPT_FOLDER`), where it
stays a photo of the library.

The queue is a folder (``paths.UPLOAD_DIR``): the files of the photos and
``queue.json``. The service adds the uploads, the photo update process takes the
first one (under a lock file); a restart goes on with it.
"""

import fcntl
import json
import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from epiframe.core.files import write_bytes_atomic, write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.service.hold import hold_end

STATE_NAME = "queue.json"
LOCK_NAME = "queue.lock"
FILE_PREFIX = "upload-"
KEPT_FOLDER = "Uploads"  # in the local folder: the uploads kept in the library
KEEP_WORD = "keep"

log = get_logger("uploads")


@dataclass(frozen=True)
class Options:
    """What the uploader asked for: how long (``time``: empty for the usual
    time), whether it stays in the library, the caption of the photo info."""

    time: str = ""
    keep: bool = False
    caption: str = ""

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Options":
        return cls(_text(data, "time"), bool(data.get("keep")), _text(data, "caption"))


def _text(data: dict[str, Any], name: str) -> str:
    return str(data.get(name) or "")


def _timestamp(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


@dataclass(frozen=True)
class Upload:
    """An uploaded photo: its ``file`` in the queue folder, the name of who sent
    it (for the caption of the bot: no address, no chat number), its options,
    the Telegram album (``group``) and, once shown, the end of its time
    (``until``: a timestamp, ``None``: the usual time)."""

    file: str
    sender: str = ""
    options: Options = field(default_factory=Options)
    group: str = ""
    until: float | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Upload":
        return cls(
            str(data["file"]),
            _text(data, "sender"),
            Options.from_json(data.get("options") or {}),
            _text(data, "group"),
            _timestamp(data.get("until")),
        )


@dataclass(frozen=True)
class Added:
    """Where a new upload is: ``position`` 1 is the next one; ``at_once``: it is
    shown now (no upload on the frame and none waits)."""

    position: int
    at_once: bool


@dataclass
class State:
    waiting: list[Upload] = field(default_factory=list)
    shown: Upload | None = None  # the upload on the frame (until the next change)

    @classmethod
    def read(cls, path: Path) -> "State":
        """The queue in ``path``; an empty one when it is missing or damaged."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            shown = data.get("shown")
            return cls(
                [Upload.from_json(item) for item in data.get("waiting", [])],
                Upload.from_json(shown) if shown else None,
            )
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            log.warning(f"The queue of the uploads can't be read: {error}")
            return cls()

    def write(self, path: Path) -> None:
        data = {
            "waiting": [asdict(upload) for upload in self.waiting],
            "shown": asdict(self.shown) if self.shown else None,
        }
        write_text_atomic(path, json.dumps(data, ensure_ascii=False) + "\n")


class UploadQueue:
    """The uploads in ``folder``."""

    def __init__(self, folder: str | os.PathLike[str]) -> None:
        self.folder = Path(folder)

    def path(self, upload: Upload) -> Path:
        return self.folder / upload.file

    def kept_name(self, upload: Upload, now: datetime) -> str:
        """The file name of ``upload`` kept in the library."""
        stem = Path(upload.file).stem.removeprefix(FILE_PREFIX)[:8]
        return f"{now:%Y%m%d-%H%M%S}-{stem}{Path(upload.file).suffix}"

    # ---------------------------------------------------------------- service

    def add(
        self,
        content: bytes,
        extension: str,
        options: Options,
        sender: str = "",
        group: str = "",
    ) -> Added:
        """Put the photo ``content`` (a file with ``extension``) at the end."""
        self.folder.mkdir(parents=True, exist_ok=True)
        name = f"{FILE_PREFIX}{uuid.uuid4().hex}.{extension.lower()}"
        write_bytes_atomic(self.folder / name, content)
        with self._state() as state:
            at_once = state.shown is None and not state.waiting
            state.waiting.append(Upload(name, sender, options, group))
            return Added(len(state.waiting), at_once)

    def apply(self, group: str, options: Options) -> int:
        """The ``options`` (a caption) for the waiting uploads of the album
        ``group``; return how many there are."""
        with self._state() as state:
            found = [upload.group == group for upload in state.waiting]
            state.waiting = [
                replace(upload, options=options) if same else upload
                for upload, same in zip(state.waiting, found, strict=True)
            ]
            return sum(found)

    def waiting(self) -> list[Upload]:
        return State.read(self._file).waiting

    def shown(self) -> Upload | None:
        """The upload on the frame (``None``: a photo of the library)."""
        return State.read(self._file).shown

    def shown_until(self) -> datetime | None:
        """The end of the time of the upload on the frame (``None``: the usual)."""
        shown = self.shown()
        if shown is None or shown.until is None:
            return None
        return datetime.fromtimestamp(shown.until).astimezone()

    def clear(self) -> int:
        """Drop the waiting uploads; return how many."""
        with self._state() as state:
            dropped, state.waiting = state.waiting, []
        for upload in dropped:
            self.path(upload).unlink(missing_ok=True)
        return len(dropped)

    # ---------------------------------------------------------- photo update

    def take(self, now: datetime) -> Upload | None:
        """The next upload, now on the frame (its time starts ``now``); the one
        shown before is removed."""
        with self._state() as state:
            if not state.waiting:
                return None
            upload = state.waiting.pop(0)
            if upload.options.time:
                upload = replace(upload, until=_end(upload.options.time, now))
            self._remove(state.shown)
            state.shown = upload
            return upload

    def done(self) -> None:
        """A photo of the library is on the frame: the upload shown is removed."""
        if not self._file.is_file():
            return
        with self._state() as state:
            self._remove(state.shown)
            state.shown = None

    # ------------------------------------------------------------------ file

    @property
    def _file(self) -> Path:
        return self.folder / STATE_NAME

    def _remove(self, upload: Upload | None) -> None:
        if upload is not None:
            self.path(upload).unlink(missing_ok=True)

    @contextmanager
    def _state(self) -> Iterator[State]:
        """The queue, written back after the block (under the lock)."""
        with locked(self.folder / LOCK_NAME):
            state = State.read(self._file)
            yield state
            state.write(self._file)


def _end(time: str, now: datetime) -> float | None:
    """The end of the time ``time`` from ``now`` (``None``: not a time)."""
    try:
        return hold_end(time, now).timestamp()
    except (ValueError, OverflowError):
        log.warning(f"Not a time of an upload: {time!r}")
        return None


def options_of(text: str, is_time: Callable[[str], bool]) -> Options:
    """The options in a caption: first words that are a time (``is_time``) or
    ``keep``, in any order, then the caption of the photo, e.g.
    ``2h keep Grandma's birthday``."""
    options, words = Options(), text.split()
    while words and (found := _option(options, words[0], is_time)) is not None:
        options = found
        words.pop(0)
    return replace(options, caption=" ".join(words))


def _option(
    options: Options, word: str, is_time: Callable[[str], bool]
) -> Options | None:
    """``options`` with the option ``word`` (``None``: not an option, or one
    given already)."""
    if word.lower() == KEEP_WORD:
        return None if options.keep else replace(options, keep=True)
    if options.time or not is_time(word):
        return None
    return replace(options, time=word)


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the lock file ``path`` (waiting for it)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_RDONLY | os.O_CREAT, 0o644)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)  # releases the lock
