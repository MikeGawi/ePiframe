"""What the frame shows for a time instead of the photo, and until when.

A message (``/message`` in the bot, ``show_message`` in the API, Home
Assistant) or an image from an address (``/image``, ``show_image``: e.g. the
snapshot of a doorbell camera; converted like a photo, with the tiles and the
weather) or a picture of a plugin (``owner``: its folder, e.g. the cover of the
song playing; on the whole display) is temporary content: the scheduled photo
changes wait while it is shown, then the same photo comes back (with fresh overlays), or
the next one when its time has passed meanwhile. A photo asked for (next, an
upload) or ``resume`` ends it at once.

It is kept in a small file (``paths.TEMPORARY_FILE``): the update process
(``epiframe prepare --temporary``) draws it from there, and a restart of the
service goes on with it. The picture is made next to the converted photo
(:func:`picture_file`).
"""

import json
import os
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from epiframe.core.files import write_text_atomic

PICTURE_PREFIX = "temporary_"  # + photo_convert_filename: the picture to show
ORIGINAL_NAME = "temporary_original"  # + the extension: a downloaded image
MAX_TEXT = 200  # characters of a message


class Kind(StrEnum):
    MESSAGE = "message"
    IMAGE = "image"

    @property
    def label(self) -> str:
        """For the status: ``Message until 18:00``."""
        return self.value.capitalize()


class Layout(StrEnum):
    """The look of a message: the whole screen or a strip at the bottom."""

    SCREEN = "screen"
    STRIP = "strip"

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]


@dataclass(frozen=True)
class Content:
    """A message (``text`` in the ``layout``) or an image (the file ``image``)
    shown until ``until`` (aware)."""

    kind: Kind
    until: datetime
    text: str = ""
    layout: Layout = Layout.SCREEN
    image: str = ""  # the downloaded file
    owner: str = ""  # the plugin folder that shows it (empty: a user)

    def active(self, now: datetime) -> bool:
        return now < self.until

    def ended(self, now: datetime) -> "Content":
        """The same content ending ``now`` (resumed)."""
        return replace(self, until=min(self.until, now))

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "until": self.until.timestamp(),
            "text": self.text,
            "layout": self.layout.value,
            "image": self.image,
            "owner": self.owner,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Content":
        return cls(
            Kind(data["kind"]),
            datetime.fromtimestamp(float(data["until"])).astimezone(),
            str(data.get("text", "")),
            Layout(data.get("layout", Layout.SCREEN)),
            str(data.get("image", "")),
            str(data.get("owner", "")),
        )


class ContentFile:
    """The temporary content kept in the file ``path``."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)

    def read(self) -> Content | None:
        """The content; ``None`` without it (or with a damaged file)."""
        try:
            return Content.from_json(json.loads(self.path.read_text()))
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            return None

    def save(self, content: Content) -> None:
        write_text_atomic(self.path, json.dumps(content.to_json()) + "\n")

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)


def picture_file(target: Path) -> Path:
    """The picture of the temporary content next to the converted photo
    ``target``."""
    return target.with_name(PICTURE_PREFIX + target.name)
