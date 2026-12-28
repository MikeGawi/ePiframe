"""The information of the shown photo: when it was taken, where, its caption,
its source.

Made at the photo change (the place may need the network) and kept as a JSON
file next to the converted photo (:func:`info_file`): the overlays put on the
photo again between the photo changes draw it from there, without the network,
and the bot sends it as the caption of the photo (:meth:`PhotoInfo.bot_caption`).
The stamp shows only what its settings choose (:meth:`PhotoInfo.shown`).
"""

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

from epiframe.tiles.names import LANGUAGES

INFO_PREFIX = "info_"
SEPARATOR = " · "
PAIR_SEPARATOR = " | "  # between the texts of the two photos of a pair
MISSING = "\N{EN DASH}"  # the text of the photo of a pair that has none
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
    """What the photo info stamp shows (empty values: not shown); ``source``:
    where the photo comes from (only in the caption of the bot); ``second``: the
    info of the second photo of a pair, empty when it has none (the corner stamp
    goes on each photo, a line of the tile and of the bot shows both: the first
    one, then the second one, a dash for one without it, the same text once)."""

    taken: datetime | None = None
    place: str = ""
    caption: str = ""
    second: "PhotoInfo | None" = None
    source: str = ""

    def __bool__(self) -> bool:
        return bool(self.taken or self.place or self.caption or self.second)

    def shown(self, *, date: bool, place: bool, caption: bool) -> "PhotoInfo":
        """Only the parts the stamp shows (no source)."""
        return PhotoInfo(
            self.taken if date else None,
            self.place if place else "",
            self.caption if caption else "",
            self.second.shown(date=date, place=place, caption=caption)
            if self.second is not None
            else None,
        )

    def halves(self) -> tuple["PhotoInfo", "PhotoInfo"]:
        """The info of each photo of a pair (the second one empty when this is
        no pair)."""
        return replace(self, second=None), self.second or PhotoInfo()

    def bot_caption(self, language: str) -> str:
        """The caption of the photo sent by the bot: the caption, the date and the
        place, the source (each line: one of a pair or both)."""
        lines = (
            self._both(lambda info: info.caption),
            self._both(lambda info: info.when_where(language)),
            self._both(lambda info: info.source),
        )
        return "\n".join(text for text in lines if text)

    def _both(self, text: Callable[["PhotoInfo"], str]) -> str:
        """``text`` of this photo and of the second one of a pair."""
        first = text(self)
        if self.second is None:
            return first
        other = text(self.second)
        if other == first:
            return first
        return f"{first or MISSING}{PAIR_SEPARATOR}{other or MISSING}"

    def date(self, language: str) -> str:
        """The date taken in ``language``, e.g. ``15 December 2024``."""
        if self.taken is None:
            return ""
        names = LANGUAGES.get(language, LANGUAGES["en"])
        month = names.month_in_date(self.taken.month)
        return f"{names.date.format(day=self.taken.day, month=month)} {self.taken.year}"

    def stamp_lines(self, language: str) -> list[str]:
        """The lines of the corner stamp: the caption, then the date and the place."""
        lines = (
            self._both(lambda info: info.caption),
            self._both(lambda info: info.when_where(language)),
        )
        return [text for text in lines if text]

    def when_where(self, language: str) -> str:
        """The date and the place of this photo in one line."""
        return SEPARATOR.join(
            text for text in (self.date(language), self.place) if text
        )

    def tile_lines(self, language: str) -> list[str]:
        """The lines of the tile: the date, the place, the caption."""
        lines = (
            self._both(lambda info: info.date(language)),
            self._both(lambda info: info.place),
            self._both(lambda info: info.caption),
        )
        return [text for text in lines if text]

    # ------------------------------------------------------------------- file

    def write(self, path: Path) -> None:
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(self._data(), ensure_ascii=False), encoding="utf-8"
        )
        temporary.replace(path)  # the overlays may be reading it

    def _data(self) -> dict[str, object]:
        data = asdict(self)
        data["taken"] = self.taken.isoformat() if self.taken else None
        data["second"] = self.second._data() if self.second is not None else None
        return data

    @classmethod
    def read(cls, path: Path) -> "PhotoInfo":
        """The info in ``path`` (empty when there is none or it can't be read)."""
        try:
            return cls._from(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()

    @classmethod
    def _from(cls, data: dict[str, object]) -> "PhotoInfo":
        taken, second = data.get("taken"), data.get("second")
        return cls(
            datetime.fromisoformat(str(taken)) if taken else None,
            _text(data, "place"),
            _text(data, "caption"),
            cls._from(second) if isinstance(second, dict) else None,
            _text(data, "source"),
        )


def _text(data: dict[str, object], name: str) -> str:
    return str(data.get(name) or "")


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
