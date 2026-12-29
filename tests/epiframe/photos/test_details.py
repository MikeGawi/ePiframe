from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from epiframe.photos.details import (
    EXIF_IFD,
    GPS_IFD,
    MAGICK_PATTERN,
    ORIENTATION,
    coordinate,
    exif_time,
    place,
    read_details,
    read_with_magick,
    read_with_pillow,
    upright,
)
from epiframe.photos.model import Details
from epiframe.processing.imagemagick import ImageMagickError

TAKEN = datetime(2019, 7, 1, 12, 30)


class FakeMagick:
    def __init__(self, output: str = "", error: Exception | None = None) -> None:
        self.output = output
        self.error = error
        self.asked: list[tuple[str, str]] = []

    def ping(self, file: str, pattern: str) -> str:
        self.asked.append((file, pattern))
        if self.error:
            raise self.error
        return self.output


def write_photo(
    path: Path,
    size: tuple[int, int] = (40, 30),
    image_format: str = "JPEG",
    **tags: Any,
) -> str:
    """A photo with the EXIF ``tags``: orientation, original, digitized, gps."""
    exif = Image.Exif()
    if "orientation" in tags:
        exif[ORIENTATION] = tags["orientation"]
    inner = exif.get_ifd(EXIF_IFD)
    for tag, name in ((0x9003, "original"), (0x9004, "digitized")):
        if name in tags:
            inner[tag] = tags[name]
    if "gps" in tags:
        exif.get_ifd(GPS_IFD).update(tags["gps"])
    Image.new("RGB", size, "red").save(path, image_format, exif=exif.tobytes())
    return str(path)


GPS = {1: "N", 2: (50.0, 3.0, 36.0), 3: "W", 4: (19.0, 56.0, 24.0)}


def test_details_of_a_jpeg(tmp_path: Path) -> None:
    path = write_photo(
        tmp_path / "a.jpg",
        orientation=6,
        original="2019:07:01 12:30:00",
        digitized="2020:01:01 00:00:00",
        gps=GPS,
    )

    details = read_with_pillow(path)

    assert details.taken == TAKEN
    assert (details.width, details.height) == (30, 40)  # turned upright
    assert details.portrait
    assert details.latitude == pytest.approx(50.06)
    assert details.longitude == pytest.approx(-19.94)


def test_digitized_time_without_the_original(tmp_path: Path) -> None:
    path = write_photo(tmp_path / "a.jpg", digitized="2019:07:01 12:30:00")

    assert read_with_pillow(path).taken == TAKEN


def test_photo_without_exif(tmp_path: Path) -> None:
    path = tmp_path / "a.png"
    Image.new("RGB", (40, 30)).save(path)

    assert read_with_pillow(str(path)) == Details(None, 40, 30)


def test_png_is_not_decoded_for_its_exif(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.png"
    Image.new("RGB", (40, 30)).save(path)

    def load(image: Image.Image) -> None:
        raise AssertionError("decoded")

    monkeypatch.setattr(Image.Image, "load", load)

    assert read_with_pillow(str(path)).width == 40


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2019:07:01 12:30:00", TAKEN),
        (b"2019:07:01 12:30:00\x00", TAKEN),
        ("2019:07:01 12:30:00+02:00", TAKEN),
        (" 2019:07:01 12:30:00 ", TAKEN),
        ("0000:00:00 00:00:00", None),
        ("1800:01:01 00:00:00", None),
        ("2019-07-01 12:30:00", None),
        ("", None),
        (None, None),
        (20190701, None),
    ],
)
def test_exif_time(value: object, expected: datetime | None) -> None:
    assert exif_time(value) == expected


@pytest.mark.parametrize(
    ("orientation", "expected"),
    [(None, (4, 3)), (1, (4, 3)), (3, (4, 3)), (5, (3, 4)), (6, (3, 4)), (8, (3, 4))],
)
def test_upright(orientation: object, expected: tuple[int, int]) -> None:
    assert upright(4, 3, orientation) == expected


@pytest.mark.parametrize(
    ("parts", "reference", "expected"),
    [
        ((50, 30, 0), "N", 50.5),
        ((50, 30, 0), "S", -50.5),
        ((19, 0, 36), "w", -19.01),
        ((19, 0, 36), "e", 19.01),
        ([Fraction(1, 2), 0, 0], None, 0.5),
        ((IFDRational(1, 0), 0, 0), "N", None),  # 0/0: not a number
        ((1, 2), "N", None),
        (("x", 0, 0), "N", None),
        (None, "N", None),
        (5, "N", None),
    ],
)
def test_coordinate(parts: Any, reference: object, expected: float | None) -> None:
    result = coordinate(parts, reference)

    assert result == (pytest.approx(expected) if expected is not None else None)


@pytest.mark.parametrize(
    ("latitude", "longitude", "expected"),
    [
        (50.0, 19.9, (50.0, 19.9)),
        (-90.0, 180.0, (-90.0, 180.0)),
        (0.0, 0.0, (None, None)),
        (91.0, 0.0, (None, None)),
        (0.0, -181.0, (None, None)),
        (None, 19.9, (None, None)),
        (50.0, None, (None, None)),
    ],
)
def test_place(
    latitude: float | None,
    longitude: float | None,
    expected: tuple[float | None, float | None],
) -> None:
    assert place(latitude, longitude) == expected


MAGICK_OUTPUT = (
    "4000|3000|6|2019:07:01 12:30:00|2020:01:01 00:00:00|N|50/1, 3/1, 36/1"
    "|W|19/1, 56/1, 2400/100"
)


def test_details_from_imagemagick() -> None:
    magick = FakeMagick(MAGICK_OUTPUT)

    details = read_with_magick("a.heic", magick)

    assert magick.asked == [("a.heic", MAGICK_PATTERN)]
    assert details.taken == TAKEN
    assert (details.width, details.height) == (3000, 4000)
    assert details.latitude == pytest.approx(50.06)
    assert details.longitude == pytest.approx(-19.94)


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("", Details()),
        ("1|2|3", Details()),
        ("4000|3000|||||||", Details(None, 4000, 3000)),
        ("x|3000|1||2019:07:01 12:30:00||||", Details(TAKEN)),
        ("4000|3000|1||||50/0, 0/1, 0/1||19/1, 0/1, 0/1", Details(None, 4000, 3000)),
        ("4000|3000|1||||a, b, c|E|19/1, 0/1, 0/1", Details(None, 4000, 3000)),
    ],
)
def test_incomplete_imagemagick_details(output: str, expected: Details) -> None:
    assert read_with_magick("a.heic", FakeMagick(output)) == expected


def test_imagemagick_reads_what_pillow_cant(tmp_path: Path) -> None:
    path = tmp_path / "a.heic"
    path.write_bytes(b"not an image Pillow knows")
    magick = FakeMagick(MAGICK_OUTPUT)

    assert read_details(str(path), magick).taken == TAKEN
    assert magick.asked


def test_pillow_first(tmp_path: Path) -> None:
    path = write_photo(tmp_path / "a.jpg", original="2019:07:01 12:30:00")
    magick = FakeMagick(MAGICK_OUTPUT)

    assert read_details(path, magick).taken == TAKEN
    assert magick.asked == []


@pytest.mark.parametrize(
    "magick", [None, FakeMagick(error=ImageMagickError("no delegate"))]
)
def test_unreadable_file_has_no_details(
    tmp_path: Path, magick: FakeMagick | None
) -> None:
    path = tmp_path / "a.heic"
    path.write_bytes(b"x")

    assert read_details(str(path), magick) == Details()


def test_missing_file_has_no_details(tmp_path: Path) -> None:
    assert read_details(str(tmp_path / "gone.jpg")) == Details()


def test_damaged_exif_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_photo(tmp_path / "a.jpg")

    def broken(image: Image.Image) -> Image.Exif:
        raise SyntaxError("damaged")

    monkeypatch.setattr(Image.Image, "getexif", broken)

    assert read_details(path, FakeMagick("40|30|1||||||")) == Details(None, 40, 30)


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [(3, 4, True), (4, 3, False), (4, 4, False), (None, 4, None), (0, 4, None)],
)
def test_portrait(width: int | None, height: int | None, expected: bool | None) -> None:
    assert Details(width=width, height=height).portrait is expected


def test_details_take_local_time() -> None:
    aware = datetime(2019, 7, 1, 10, 30, 0, 5, tzinfo=UTC)

    taken = Details(aware).taken

    assert taken is not None
    assert taken.tzinfo is None
    assert taken == aware.astimezone().replace(tzinfo=None, microsecond=0)
