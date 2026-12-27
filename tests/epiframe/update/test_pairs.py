from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from epiframe.photos.index import PhotoIndex
from epiframe.photos.info import PhotoInfo
from epiframe.photos.model import Details, Photo
from epiframe.photos.queue import State
from epiframe.photos.selection import Selection
from epiframe.processing.imagemagick import ConvertSettings, ImageMagickError
from epiframe.processing.orientation import SafeMargins
from epiframe.update.cadence import Turn
from epiframe.update.fetch import Fetched
from epiframe.update.flow import Mode, PhotoUpdate
from epiframe.update.pair_layout import pair_shape
from epiframe.update.pipeline import Pipeline
from epiframe.update.queued import Taken
from tests.epiframe.update.conftest import add_photo

MakeUpdate = Callable[..., PhotoUpdate]
PORTRAIT = Details(width=30, height=40)
LANDSCAPE = Details(width=40, height=30)
# found in this order, oldest first: a, b, c, d
SHAPES = {"a.jpg": PORTRAIT, "b.jpg": LANDSCAPE, "c.jpg": PORTRAIT, "d.jpg": PORTRAIT}


def test_pair_shape() -> None:
    side = pair_shape(ConvertSettings(800, 480, enhance=False))
    assert (side.portrait, side.stacked, side.gap) == (True, False, 8)
    assert (side.half.width, side.half.height, side.half.enhance) == (396, 480, True)

    stacked = pair_shape(ConvertSettings(800, 480, rotation=90))
    assert (stacked.portrait, stacked.stacked) == (False, True)
    assert (stacked.half.width, stacked.half.height) == (480, 396)

    margins = pair_shape(ConvertSettings(800, 480, margins=SafeMargins(right=200)))
    assert (margins.half.width, margins.half.height, margins.gap) == (297, 480, 6)
    assert margins.half.margins == SafeMargins()

    touching = pair_shape(ConvertSettings(800, 480, pair_gap="none"))
    assert (touching.gap, touching.half.width, touching.half.height) == (0, 400, 480)


@pytest.fixture
def make_update(
    make_pipeline: Callable[..., Pipeline], plugins: MagicMock, tmp_path: Path
) -> MakeUpdate:
    def make(mode: Mode = Mode.PREPARE, **entries: str) -> PhotoUpdate:
        pipeline = make_pipeline(**({"photo_pairs": "1", "sorting": "asc"} | entries))
        update = PhotoUpdate(pipeline.config, plugins, pipeline, mode)
        with PhotoIndex(tmp_path / "photos.db") as index:
            update.sources.sync(index)
            found = _indexed(index)
            index.set_details(
                [replace(found(name), details=shape) for name, shape in SHAPES.items()]
            )
        update.sources.sync = lambda index, **_: None  # type: ignore[method-assign]
        return update

    return make


def _indexed(index: PhotoIndex) -> Callable[[str], Photo]:
    photos = {Path(photo.id).name: photo for photo in _all(index)}
    return photos.__getitem__


def _all(index: PhotoIndex) -> list[Photo]:
    found = []
    after = None
    for _ in range(index.count()):
        photo = index.next_photo(Selection(), after=after)
        assert photo is not None
        found.append(photo)
        after = photo
    return found


@pytest.fixture(autouse=True)
def photos(tmp_path: Path) -> list[Path]:
    return [
        add_photo(tmp_path / "photos", name, 1_600_000_000 + number)
        for number, name in enumerate(SHAPES)
    ]


@pytest.fixture
def joined(magick: MagicMock) -> list[tuple[str, ...]]:
    """The pairs joined (the names of their files); the joined file is made."""
    pairs: list[tuple[str, ...]] = []

    def pair(sources: tuple[str, str], target: str, *_: Any, **__: Any) -> None:
        assert all(Path(source).is_file() for source in sources)
        pairs.append(tuple(Path(source).name for source in sources))
        Path(target).write_bytes(b"pair")

    magick.pair.side_effect = pair
    return pairs


def state(tmp_path: Path) -> tuple[str | None, str | None, set[str]]:
    """The photo on the frame, the last shown one and the shown ones."""
    with PhotoIndex(tmp_path / "photos.db") as index:
        on_frame, last = index.on_frame(), index.last_shown()
        shown = {
            Path(photo.id).name
            for photo in _all(index)
            if not index.is_broken(photo)
            and index._connection.execute(
                "SELECT shown FROM photos WHERE id = ?", (photo.id,)
            ).fetchone()[0]
        }
    return (
        Path(on_frame.id).name if on_frame else None,
        Path(last.id).name if last else None,
        shown,
    )


def test_two_portrait_photos(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], tmp_path: Path
) -> None:
    make_update().run()

    assert joined == [("pair_1_origphoto.jpg", "pair_2_origphoto.jpg")]
    # the order goes on after the first one: b comes next
    assert state(tmp_path) == ("a.jpg", "a.jpg", {"a.jpg", "c.jpg"})
    assert sorted(path.name for path in Path().glob("*photo*.jpg")) == ["origphoto.jpg"]
    assert Path("origphoto.jpg").read_bytes() == b"pair"

    make_update().run()  # b is landscape: alone

    assert len(joined) == 1
    assert state(tmp_path)[0] == "b.jpg"


def test_the_pair_of_the_random_order(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], tmp_path: Path
) -> None:
    update = make_update(randomize="1")
    with PhotoIndex(tmp_path / "photos.db") as index:
        index.mark_shown(_indexed(index)("b.jpg"), Selection())

    update.run()
    assert len(state(tmp_path)[2]) == 3  # b and a pair of the portraits
    make_update(randomize="1").run()

    # the last portrait alone: the others were shown in this cycle
    assert len(joined) == 1
    assert state(tmp_path)[2] == {"a.jpg", "b.jpg", "c.jpg", "d.jpg"}


def test_no_photo_to_pair_with(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], tmp_path: Path
) -> None:
    before_c = datetime.fromtimestamp(1_600_000_002).strftime("%Y-%m-%d %H:%M:%S")
    update = make_update(photos_to=before_c)  # a and b only

    update.run()

    assert joined == []
    assert state(tmp_path)[0] == "a.jpg"
    assert Path("origphoto.jpg").is_file()


def test_pairs_off(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], tmp_path: Path
) -> None:
    make_update(photo_pairs="0").run()

    assert joined == []
    assert state(tmp_path)[2] == {"a.jpg"}


def test_not_joined(
    make_update: MakeUpdate,
    magick: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    magick.pair.side_effect = ImageMagickError("no memory")

    make_update().run()

    assert state(tmp_path)[2] == {"a.jpg"}  # c waits for its turn
    assert (
        Path("origphoto.jpg").read_bytes() == (tmp_path / "photos/a.jpg").read_bytes()
    )
    assert not list(Path().glob("pair_*"))
    assert "Fail! no memory" in caplog.messages


def test_the_second_photo_not_retrieved(
    make_update: MakeUpdate,
    joined: list[tuple[str, ...]],
    photos: list[Path],
    tmp_path: Path,
) -> None:
    update = make_update()
    photos[2].unlink()  # c.jpg

    update.run()

    assert joined == []
    assert state(tmp_path)[0] == "a.jpg"
    assert Path("origphoto.jpg").is_file()


def test_a_broken_second_photo(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], tmp_path: Path
) -> None:
    update = make_update()
    with PhotoIndex(tmp_path / "photos.db") as index:
        broken = _indexed(index)("c.jpg")
        first = _indexed(index)("b.jpg")
        index.converted(first, [broken])
        index.converted(first, [broken])

    update.run()

    assert joined == []


def test_the_second_photo_from_the_queue(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], tmp_path: Path
) -> None:
    update = make_update()
    with PhotoIndex(tmp_path / "photos.db") as index:
        for name in ("a.jpg", "b.jpg", "d.jpg"):
            index.enqueue(_indexed(index)(name), State.READY)

    update.run()

    assert len(joined) == 1
    assert state(tmp_path)[2] == {"a.jpg", "d.jpg"}  # d of the queue, not c
    with PhotoIndex(tmp_path / "photos.db") as index:
        assert [Path(entry.photo.id).name for entry in index.queued()] == ["b.jpg"]


def test_test_mode_doesnt_count_the_second_photo(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], tmp_path: Path
) -> None:
    make_update(Mode.NO_SKIP).run()

    assert len(joined) == 1
    assert state(tmp_path)[2] == set()


def test_the_info_of_both(
    make_update: MakeUpdate,
    joined: list[tuple[str, ...]],
    magick: MagicMock,
) -> None:
    magick.comment.side_effect = lambda file: (
        "Sanki" if Path(file).name == "pair_2_origphoto.jpg" else "Wigilia"
    )
    update = make_update(show_photo_info="1", info_caption="1", info_place="0")
    update.pipeline.prepare = MagicMock()  # type: ignore[method-assign]

    update.run()

    info: PhotoInfo = update.pipeline.prepare.call_args.args[2]
    assert info.caption == "Wigilia"
    assert info.second is not None
    assert info.second.caption == "Sanki"


def test_a_pair_without_info_is_still_a_pair(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], magick: MagicMock
) -> None:
    magick.comment.return_value = ""
    update = make_update(show_photo_info="1", info_caption="1", info_date="0")
    update.pipeline.prepare = MagicMock()  # type: ignore[method-assign]

    update.run()

    info: PhotoInfo = update.pipeline.prepare.call_args.args[2]
    assert info.second == PhotoInfo()


@pytest.mark.parametrize(("hot_words", "kept"), [((2, 4), "4"), ((3, 2), "3")])
def test_the_longer_hot_word(
    make_update: MakeUpdate,
    joined: list[tuple[str, ...]],
    magick: MagicMock,
    hot_words: tuple[int, int],
    kept: str,
) -> None:
    first, second = hot_words
    magick.comment.side_effect = lambda file: (
        f"Frame {second}"
        if Path(file).name == "pair_2_origphoto.jpg"
        else f"Frame {first}"
    )

    make_update(interval_mult="1").run()

    assert Path("time").read_text().strip() == kept


def test_only_usual_photos_are_paired(
    make_update: MakeUpdate, joined: list[tuple[str, ...]], tmp_path: Path
) -> None:
    update = make_update()
    with PhotoIndex(tmp_path / "photos.db") as index:
        photo = _indexed(index)("a.jpg")
        taken = Taken(photo, Fetched(Path("origphoto.jpg")))
        pooled = replace(taken, pooled=True)
        cadence = Turn(Selection(), usual=False)

        assert update.pairs.second(index, Turn(Selection()), pooled, mark=True) is None
        assert update.pairs.second(index, cadence, taken, mark=True) is None
        unknown = Taken(Photo("x.jpg", "Local", photo.created), taken.fetched)
        assert update.pairs.second(index, Turn(Selection()), unknown, mark=True) is None
