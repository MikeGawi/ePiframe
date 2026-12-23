"""The information of the shown photo: when it was taken, where, its caption.

Made at the photo change (the place may need the network) and kept as a JSON
file next to the converted photo (:func:`info_file`): the overlays put on the
photo again between the photo changes draw it from there, without the network.
"""

import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from epiframe.tiles.names import LANGUAGES

INFO_PREFIX = "info_"
SEPARATOR = " · "
MAX_CAPTION = 120  # characters; the stamp shortens it to its width too
ELLIPSIS = "…"
# comments that programs and cameras write into the image files
PROGRAMS = re.compile(
    r"(created with|creator:|file written by|optimized by|processed by|compressed by"
    r"|lead technologies|intel\(r\) jpeg|ijg jpeg|applemark)",
    re.IGNORECASE,
)
CAMERAS = re.compile(r"(\w+ )?(digital (still )?camera|dsc)", re.IGNORECASE)


@dataclass(frozen=True)
class PhotoInfo:
    """What the photo info stamp shows (empty values: not shown)."""

    taken: datetime | None = None
    place: str = ""
    caption: str = ""

    def __bool__(self) -> bool:
        return bool(self.taken or self.place or self.caption)

    def date(self, language: str) -> str:
        """The date taken in ``language``, e.g. ``15 December 2024``."""
        if self.taken is None:
            return ""
        names = LANGUAGES.get(language, LANGUAGES["en"])
        month = names.month_in_date(self.taken.month)
        return f"{names.date.format(day=self.taken.day, month=month)} {self.taken.year}"

    def stamp_lines(self, language: str) -> list[str]:
        """The lines of the corner stamp: the caption, then the date and the place."""
        when_where = SEPARATOR.join(
            text for text in (self.date(language), self.place) if text
        )
        return [text for text in (self.caption, when_where) if text]

    def tile_lines(self, language: str) -> list[str]:
        """The lines of the tile: the date, the place, the caption."""
        return [
            text for text in (self.date(language), self.place, self.caption) if text
        ]

    # ------------------------------------------------------------------- file

    def write(self, path: Path) -> None:
        data = asdict(self)
        data["taken"] = self.taken.isoformat() if self.taken else None
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)  # the overlays may be reading it

    @classmethod
    def read(cls, path: Path) -> "PhotoInfo":
        """The info in ``path`` (empty when there is none or it can't be read)."""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            taken = data.get("taken")
            return cls(
                datetime.fromisoformat(taken) if taken else None,
                str(data.get("place") or ""),
                str(data.get("caption") or ""),
            )
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()


def info_file(target: Path) -> Path:
    """The info of the photo converted to ``target``."""
    return target.with_name(f"{INFO_PREFIX}{target.stem}.json")


def caption_text(text: str, hot_word: str = "") -> str:
    """The caption of a photo from its description or image comment: without the
    ``hot_word`` (and its number), one line, shortened; empty for a comment
    written by a camera or a program."""
    text = " ".join(_without(text, hot_word.strip()).split())
    if _written_by_software(text) or not any(char.isalnum() for char in text):
        return ""
    if len(text) > MAX_CAPTION:
        text = text[: MAX_CAPTION - 1].rstrip() + ELLIPSIS
    return text


def _without(text: str, hot_word: str) -> str:
    """``text`` without the ``hot_word`` and its number."""
    if not hot_word:
        return text
    return re.sub(re.escape(hot_word) + r"\s*\d*", "", text, flags=re.IGNORECASE)


def _written_by_software(text: str) -> bool:
    return bool(PROGRAMS.match(text) or CAMERAS.fullmatch(text))
