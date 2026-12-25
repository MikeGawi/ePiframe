"""Which photos the photo change picks from, by the cadence of the plugin sources
(:mod:`epiframe.plugins.cadence`).

- A source ``instead`` within its hours: only its pictures (of all such sources).
- Else a source ``between`` within its hours whose turn came (``every_photos``
  other photos since its last picture, counted in its source state): one of its
  pictures (the one that waited longest first).
- Else the usual photos (the filter of the settings), without the sources that
  aren't ``with`` or not within their hours.

A source's pictures are picked at random (each once per its cycle) and don't
move the order of the usual photos; the date filter of the settings is for the
usual photos only. A source without photos (unavailable, empty) gives its turn
to the usual photos. Wrong cadence settings count as ``with`` (logged).
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Protocol

from epiframe.core.logs import get_logger
from epiframe.photos.index import PhotoIndex
from epiframe.photos.selection import Selection
from epiframe.plugins.cadence import Cadence, Mode

WAITED_KEY = "cadence:waited"  # other photos shown since the source's last picture

log = get_logger("update")


class Settings(Protocol):
    def get(self, name: str) -> str: ...


class Source(Protocol):
    """A source plugin (:class:`~epiframe.plugins.base.Plugin`)."""

    @property
    def name(self) -> str: ...

    @property
    def source(self) -> str: ...

    @property
    def path(self) -> Path: ...

    @property
    def folder(self) -> str: ...


@dataclass(frozen=True)
class Turn:
    """What the photo change picks from: ``selection``; ``usual``: the usual
    photos (their order, remembered as the last shown); ``between``: the source
    whose turn it is; ``waiting``: the ``between`` sources whose wait grows
    with a usual photo."""

    selection: Selection
    usual: bool = True
    between: str | None = None
    waiting: frozenset[str] = frozenset()


def plan_turn(
    config: Settings,
    sources: Iterable[Source],
    index: PhotoIndex,
    selection: Selection,
    now: datetime | None = None,
) -> Turn:
    """The turn of this photo change (``selection``: of the usual photos)."""
    coordinates = (config.get("lat"), config.get("lon"))
    cadences = {source.source: _cadence(source) for source in sources}
    active = _active_now(cadences, now or datetime.now(), coordinates)
    turn = _source_turn(index, cadences, active)
    if turn is not None:
        return turn
    waiting = _of(cadences, active, Mode.BETWEEN)
    hidden = frozenset(cadences) - _of(cadences, active, Mode.WITH)
    return Turn(replace(selection, excluded=hidden), waiting=waiting)


def not_usual(sources: Iterable[Source]) -> frozenset[str]:
    """The sources that are never among the usual photos (not ``with``): the
    prefetch queue doesn't pick their pictures."""
    return frozenset(
        source.source for source in sources if _cadence(source).mode is not Mode.WITH
    )


def turn_shown(index: PhotoIndex, turn: Turn) -> None:
    """Count the picture of ``turn`` as shown (the waits of the sources)."""
    if turn.between is not None:
        index.set_source_state(turn.between, {WAITED_KEY: "0"})
        return
    for name in turn.waiting:
        waited = _waited(index, name)
        index.set_source_state(name, {WAITED_KEY: str(waited + 1)})


def _cadence(source: Source) -> Cadence:
    try:
        return Cadence.of(source)
    except Exception as error:
        log.error(f"Wrong cadence of plugin '{source.name}' (used as 'with'): {error}")
        return Cadence()


def _active(
    name: str, cadence: Cadence, now: datetime, coordinates: tuple[str, str]
) -> bool:
    try:
        return cadence.active(now, coordinates)
    except ValueError as error:
        log.error(f"The hours of the cadence of {name} can't be used: {error}")
        return False


def _source_turn(
    index: PhotoIndex, cadences: dict[str, Cadence], active: Collection[str]
) -> Turn | None:
    """The turn of the sources ``instead`` (with photos), or of a ``between``
    source whose wait came (``None``: of the usual photos)."""
    instead = _of(cadences, active, Mode.INSTEAD)
    if instead and index.count(Selection(sources=instead)):
        return Turn(Selection(sources=instead), usual=False)
    due = _due(index, cadences, _of(cadences, active, Mode.BETWEEN))
    if due is None:
        return None
    return Turn(Selection(sources=frozenset({due})), usual=False, between=due)


def _active_now(
    cadences: dict[str, Cadence], now: datetime, coordinates: tuple[str, str]
) -> set[str]:
    """The sources within their hours."""
    return {
        name
        for name, cadence in cadences.items()
        if _active(name, cadence, now, coordinates)
    }


def _of(
    cadences: dict[str, Cadence], active: Collection[str], mode: Mode
) -> frozenset[str]:
    return frozenset(name for name in active if cadences[name].mode is mode)


def _waited(index: PhotoIndex, name: str) -> int:
    value = index.source_state(name).get(WAITED_KEY, "0")
    return int(value) if value.isdigit() else 0


def _due(
    index: PhotoIndex, cadences: dict[str, Cadence], waiting: Collection[str]
) -> str | None:
    """The ``between`` source whose turn came (with photos), the longest
    overdue first (then by name)."""
    overdue = sorted(
        (cadences[name].every - _waited(index, name), name)
        for name in waiting
        if _waited(index, name) >= cadences[name].every
    )
    return next(
        (
            name
            for _, name in overdue
            if index.count(Selection(sources=frozenset({name})))
        ),
        None,
    )
