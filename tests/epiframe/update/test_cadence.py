from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest

from epiframe.photos.index import PhotoIndex
from epiframe.photos.model import Photo
from epiframe.photos.selection import Selection
from epiframe.plugins.cadence import CadenceConfig, cadence_file
from epiframe.update.cadence import WAITED_KEY, Turn, plan_turn, turn_shown

EVENING = datetime(2026, 12, 21, 20)
CREATED = datetime(2024, 5, 1)
USUAL = Selection(after=datetime(2020, 1, 1))


@dataclass(frozen=True)
class Source:
    path: Path

    @property
    def folder(self) -> str:
        return self.path.name

    @property
    def name(self) -> str:
        return self.folder.capitalize()

    @property
    def source(self) -> str:
        return f"plugin:{self.folder}"


class Config:
    def __init__(self, lat: str = "52.23", lon: str = "21.01") -> None:
        self.values = {"lat": lat, "lon": lon}

    def get(self, name: str) -> str:
        return self.values[name]


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        photo_index.add_photos([Photo("local.jpg", "Local", CREATED)])
        yield photo_index


def source(tmp_path: Path, folder: str, index: PhotoIndex, **settings: str) -> Source:
    """A source plugin with a photo and the cadence ``settings``."""
    plugin = Source(tmp_path / "plugins" / folder)
    plugin.path.parent.mkdir(exist_ok=True)
    index.add_photos([Photo(f"{folder}.jpg", plugin.source, CREATED)])
    if settings:
        config = CadenceConfig(cadence_file(plugin))
        for name, value in settings.items():
            config.set(name, value)
        config.save()
    return plugin


def plan(index: PhotoIndex, *sources: Source, config: Config | None = None) -> Turn:
    return plan_turn(config or Config(), sources, index, USUAL, EVENING)


def test_no_cadence(tmp_path: Path, index: PhotoIndex) -> None:
    turn = plan(index, source(tmp_path, "art", index))

    assert turn == Turn(USUAL)


def test_between_waits_for_its_turn(tmp_path: Path, index: PhotoIndex) -> None:
    stars = source(tmp_path, "stars", index, cadence="between", every_photos="2")
    expected = Turn(
        Selection(after=USUAL.after, excluded=frozenset({stars.source})),
        waiting=frozenset({stars.source}),
    )
    turns = []
    for _ in range(6):
        turn = plan(index, stars)
        turns.append(turn.usual)
        turn_shown(index, turn)

    assert turns == [True, True, False, True, True, False]
    assert plan(index, stars) == expected
    assert index.source_state(stars.source)[WAITED_KEY] == "0"


def test_turn_of_a_between_source(tmp_path: Path, index: PhotoIndex) -> None:
    stars = source(tmp_path, "stars", index, cadence="between", every_photos="1")
    index.set_source_state(stars.source, {WAITED_KEY: "1"})

    turn = plan(index, stars)

    assert turn == Turn(
        Selection(sources=frozenset({stars.source})), usual=False, between=stars.source
    )


def test_the_longest_waiting_first(tmp_path: Path, index: PhotoIndex) -> None:
    stars = source(tmp_path, "stars", index, cadence="between", every_photos="1")
    art = source(tmp_path, "art", index, cadence="between", every_photos="3")
    index.set_source_state(stars.source, {WAITED_KEY: "2"})
    index.set_source_state(art.source, {WAITED_KEY: "5"})

    assert plan(index, stars, art).between == art.source


def test_turn_of_a_source_without_photos(tmp_path: Path, index: PhotoIndex) -> None:
    stars = source(tmp_path, "stars", index, cadence="between", every_photos="1")
    index.remove_photos(stars.source, ["stars.jpg"])
    index.set_source_state(stars.source, {WAITED_KEY: "4"})

    assert plan(index, stars).usual


def test_instead_within_its_hours(tmp_path: Path, index: PhotoIndex) -> None:
    sky = source(
        tmp_path,
        "sky",
        index,
        cadence="instead",
        cadence_from="sunset",
        cadence_to="sunrise",
    )
    moon = source(tmp_path, "moon", index, cadence="instead")

    turn = plan(index, sky, moon)

    assert turn == Turn(Selection(sources=frozenset({sky.source, moon.source})), False)
    day = plan_turn(Config(), [sky], index, USUAL, datetime(2026, 12, 21, 12))
    assert day.selection.excluded == {sky.source}  # not by day, no other photos


def test_instead_without_photos(tmp_path: Path, index: PhotoIndex) -> None:
    sky = source(tmp_path, "sky", index, cadence="instead")
    index.remove_photos(sky.source, ["sky.jpg"])

    assert plan(index, sky).usual


def test_with_only_within_its_hours(tmp_path: Path, index: PhotoIndex) -> None:
    art = source(tmp_path, "art", index, cadence_from="8:00", cadence_to="18:00")

    assert plan(index, art).selection.excluded == {art.source}


def test_wrong_cadence_is_with(
    tmp_path: Path, index: PhotoIndex, caplog: pytest.LogCaptureFixture
) -> None:
    art = source(tmp_path, "art", index, cadence="sometimes")

    assert plan(index, art) == Turn(USUAL)
    assert "Wrong cadence of plugin 'Art' (used as 'with')" in caplog.text


def test_sun_without_a_place(
    tmp_path: Path, index: PhotoIndex, caplog: pytest.LogCaptureFixture
) -> None:
    sky = source(
        tmp_path, "sky", index, cadence="instead", cadence_from="sunset", cadence_to="-"
    )

    turn = plan(index, sky, config=Config("", ""))

    assert turn.selection.excluded == {sky.source}
    assert "The hours of the cadence of plugin:sky can't be used" in caplog.text


def test_wrong_wait_counts_as_none(tmp_path: Path, index: PhotoIndex) -> None:
    stars = source(tmp_path, "stars", index, cadence="between", every_photos="1")
    index.set_source_state(stars.source, {WAITED_KEY: "x"})

    turn = plan(index, stars)
    turn_shown(index, turn)

    assert turn.usual
    assert index.source_state(stars.source)[WAITED_KEY] == "1"
