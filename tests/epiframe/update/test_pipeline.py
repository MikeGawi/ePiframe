import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests_mock
from PIL import Image

from epiframe.config.manager import ConfigManager
from epiframe.display.controller import NO_SPI, DisplayController
from epiframe.photos import stamp as info_stamp
from epiframe.photos.info import PhotoInfo
from epiframe.photos.model import Photo
from epiframe.plugins.base import PhotoFile
from epiframe.processing.imagemagick import (
    ConvertSettings,
    ImageMagickError,
    Thumbnails,
)
from epiframe.processing.orientation import SafeMargins
from epiframe.tiles.layout import write_layout
from epiframe.tiles.model import Edge, Placement, Tile, TileSize
from epiframe.update import UpdateError
from epiframe.update.pipeline import NEW_PREFIX, WORK_PREFIX, Pipeline, clean_file
from epiframe.weather.openweather import API_URL, FORECAST_URL, Weather
from epiframe.weather.stamp import MARGIN, stamp_width
from tests.epiframe.update.conftest import add_photo, make_plugin

MakePipeline = Callable[..., Pipeline]
PHOTO = Photo("photos/a.jpg", "Local", datetime(2024, 5, 1, 10))


@pytest.fixture
def original(tmp_path: Path) -> Path:
    return add_photo(tmp_path, "origphoto.jpg")


def test_defaults(config: ConfigManager, plugins: MagicMock, magick: MagicMock) -> None:
    pipeline = Pipeline(config, plugins, magick)

    assert isinstance(pipeline.display, DisplayController)
    assert pipeline.display.settings() is config
    assert pipeline.target == Path("photo.bmp")
    assert not pipeline.hdmi


def test_convert(
    make_pipeline: MakePipeline,
    magick: MagicMock,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    pipeline = make_pipeline()

    pipeline.convert(original, pipeline.target, PHOTO)

    assert pipeline.target.read_bytes() == original.read_bytes()
    assert pipeline.clean.read_bytes() == original.read_bytes()
    magick.convert.assert_called_once_with(
        str(original),  # no plugin edits it: no copy
        "clean_photo.bmp",
        ConvertSettings.from_config(pipeline.config, hdmi=False),
        Thumbnails.from_config(pipeline.config),
    )
    magick.auto_orient.assert_not_called()
    assert caplog.messages == ["Processing the photo...", "Success!"]


def test_convert_without_thumbnails(
    make_pipeline: MakePipeline,
    magick: MagicMock,
    original: Path,
) -> None:
    make_pipeline().convert(original, Path("out.bmp"), None, thumbnails=False)

    assert magick.convert.call_args.args[3] is None


def test_conversion_error(
    make_pipeline: MakePipeline,
    magick: MagicMock,
    plugins: MagicMock,
    original: Path,
) -> None:
    magick.convert.side_effect = ImageMagickError("convert: broken")
    plugins.with_hook.return_value = [make_plugin()]
    pipeline = make_pipeline()

    with pytest.raises(UpdateError, match=r"^Fail! convert: broken$"):
        pipeline.convert(original, pipeline.target, PHOTO)

    assert list(original.parent.glob(f"{WORK_PREFIX}*")) == []


@pytest.fixture
def preprocessing(plugins: MagicMock) -> None:
    """A plugin that edits the photo before the conversion."""
    plugins.with_hook.return_value = [make_plugin()]


@pytest.mark.usefixtures("preprocessing")
@pytest.mark.parametrize(
    "turned_message", [(True, "Success!"), (False, "Success! Already upright")]
)
def test_auto_orientation_for_plugins(
    make_pipeline: MakePipeline,
    magick: MagicMock,
    original: Path,
    caplog: pytest.LogCaptureFixture,
    turned_message: tuple[bool, str],
) -> None:
    turned, message = turned_message
    magick.auto_orient.return_value = turned
    pipeline = make_pipeline(auto_orientation="1")

    pipeline.convert(original, pipeline.target, PHOTO)

    # the plugins' copy is turned, not the original
    work = original.with_name(f"{WORK_PREFIX}origphoto.jpg")
    magick.auto_orient.assert_called_once_with(str(work))
    assert not work.exists()  # 1.x left the pre_ files
    assert caplog.messages[:2] == ["Auto-orientate the photo...", message]


def test_auto_orientation_without_plugins(
    make_pipeline: MakePipeline, magick: MagicMock, original: Path
) -> None:
    pipeline = make_pipeline(auto_orientation="1")

    pipeline.convert(original, pipeline.target, PHOTO)

    magick.auto_orient.assert_not_called()  # the conversion turns it in memory
    assert magick.convert.call_args.args[2].auto_orient


def test_auto_orientation_error(
    make_pipeline: MakePipeline,
    magick: MagicMock,
    plugins: MagicMock,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    magick.auto_orient.side_effect = ImageMagickError("convert: broken")
    plugins.with_hook.return_value = [make_plugin()]
    pipeline = make_pipeline(auto_orientation="1")

    pipeline.convert(original, pipeline.target, PHOTO)

    assert "Fail! convert: broken" in caplog.messages
    assert pipeline.target.exists()


def test_plugins(
    make_pipeline: MakePipeline,
    plugins: MagicMock,
    magick: MagicMock,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    received: list[PhotoFile] = []

    def edit(photo: PhotoFile) -> None:
        received.append(photo)
        photo.path.write_bytes(b"edited " + photo.path.read_bytes())

    plugin = make_plugin(preprocess_photo=edit, postprocess_photo=edit)
    plugins.with_hook.side_effect = lambda hook: [plugin]
    pipeline = make_pipeline(horizontal="0", rotation="270")
    content = original.read_bytes()

    pipeline.convert(original, pipeline.target, PHOTO, info=INFO)

    pre, post = received
    assert pre.info == post.info == INFO
    assert pre.area == post.area == (480, 800)  # upright: a vertical frame
    assert pre.config is post.config is pipeline.config
    assert pre.path == original.with_name(f"{WORK_PREFIX}origphoto.jpg")
    assert post.path == pipeline.target.with_name(f"{NEW_PREFIX}photo.bmp")
    assert (pre.photo, pre.width, pre.height) == (PHOTO, 800, 480)
    assert (pre.horizontal, pre.rotation, pre.image_magick) == (False, 270, magick)
    assert pipeline.target.read_bytes().startswith(b"edited edited ")
    assert pipeline.clean.read_bytes().startswith(b"edited ")  # no overlays
    assert not pipeline.clean.read_bytes().startswith(b"edited edited ")
    assert not post.path.exists()
    assert original.read_bytes() == content  # the plugins edit a copy
    assert "Preprocessing photo by plugin 'Clock'..." in caplog.messages
    assert "Postprocessing photo by plugin 'Clock'..." in caplog.messages


def test_plugin_error_stops(
    make_pipeline: MakePipeline,
    plugins: MagicMock,
    original: Path,
) -> None:
    def broken(photo: PhotoFile) -> None:
        raise ValueError("broken")

    plugins.with_hook.side_effect = lambda hook: [make_plugin(preprocess_photo=broken)]
    pipeline = make_pipeline()

    with pytest.raises(ValueError, match="broken"):
        pipeline.convert(original, pipeline.target, PHOTO)

    assert list(original.parent.glob(f"{WORK_PREFIX}*")) == []


WEATHER = {"weather": [{"icon": "01d"}], "main": {"temp": 21.4}}
FORECAST: dict[str, list[object]] = {"list": []}


def test_weather_stamp(
    make_pipeline: MakePipeline,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    pipeline = make_pipeline(show_weather="1", apikey="key", lat="53.2", lon="7.7")
    Image.new("RGB", (200, 100), "white").save(original, format="BMP")

    with requests_mock.Mocker() as mocker:
        mocker.get(API_URL, json=WEATHER)
        mocker.get(FORECAST_URL, json=FORECAST)
        pipeline.convert(original, pipeline.target, PHOTO)

    assert caplog.messages[-4:] == [
        "Getting weather data...",
        "Success!",
        "Putting weather stamp...",
        "Success!",
    ]
    with Image.open(pipeline.target) as stamped:
        assert len(stamped.getcolors(maxcolors=100_000) or []) > 1  # not all white


def test_weather_error_is_logged(
    make_pipeline: MakePipeline,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    pipeline = make_pipeline(show_weather="1", apikey="secret", lat="53.2", lon="7.7")

    with requests_mock.Mocker() as mocker:
        mocker.get(API_URL, status_code=500)
        pipeline.convert(original, pipeline.target, PHOTO)

    assert caplog.messages[-2] == "Getting weather data..."
    assert caplog.messages[-1].startswith("Fail! ")
    assert "secret" not in caplog.text
    assert pipeline.target.exists()


def test_stamp_error_is_logged(
    make_pipeline: MakePipeline, original: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pipeline = make_pipeline(show_weather="1", apikey="key", lat="53.2", lon="7.7")
    Image.new("RGB", (200, 100), "white").save(original, format="BMP")

    with requests_mock.Mocker() as mocker:
        mocker.get(API_URL, json=WEATHER | {"weather": [{"icon": "99x"}]})
        mocker.get(FORECAST_URL, json=FORECAST)
        pipeline.convert(original, pipeline.target, PHOTO)

    assert caplog.messages[-2:] == [
        "Putting weather stamp...",
        "Fail! Unknown weather icon '99x'",
    ]
    assert pipeline.target.exists()


# ------------------------------------------------------------------- compose


def overlay(photo: PhotoFile) -> None:
    photo.path.write_bytes(photo.path.read_bytes() + b" overlay")


def test_compose_puts_the_overlays_on_the_clean_photo(
    make_pipeline: MakePipeline, plugins: MagicMock, magick: MagicMock
) -> None:
    plugins.with_hook.side_effect = lambda hook: (
        [make_plugin(postprocess_photo=overlay)] if hook == "postprocess_photo" else []
    )
    pipeline = make_pipeline()
    pipeline.clean.write_bytes(b"clean")
    pipeline.target.write_bytes(b"clean overlay")

    pipeline.compose(pipeline.clean, pipeline.target, None)
    pipeline.compose(pipeline.clean, pipeline.target, None)

    assert pipeline.target.read_bytes() == b"clean overlay"  # never twice
    assert pipeline.clean.read_bytes() == b"clean"
    magick.convert.assert_not_called()
    assert not Path(f"{NEW_PREFIX}photo.bmp").exists()


def test_a_failed_composition_leaves_the_shown_photo(
    make_pipeline: MakePipeline, plugins: MagicMock
) -> None:
    def broken(photo: PhotoFile) -> None:
        raise ValueError("broken")

    plugins.with_hook.side_effect = lambda hook: [make_plugin(postprocess_photo=broken)]
    pipeline = make_pipeline()
    pipeline.clean.write_bytes(b"clean")
    pipeline.target.write_bytes(b"shown")

    with pytest.raises(ValueError, match="broken"):
        pipeline.compose(pipeline.clean, pipeline.target, None)

    assert pipeline.target.read_bytes() == b"shown"
    assert not pipeline.target.with_name(f"{NEW_PREFIX}photo.bmp").exists()


def tile_plugin(draw: Any) -> MagicMock:
    plugin = make_plugin(tile_sizes=[TileSize.STRIP], draw_tile=draw)
    plugin.folder = "calendar"
    return plugin


def test_tiles_on_the_photo_and_a_strip_beside_it(
    make_pipeline: MakePipeline,
    plugins: MagicMock,
    magick: MagicMock,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def draw(tile: Tile) -> None:
        tile.image.paste("black", (0, 0, tile.width, tile.height))

    plugin = tile_plugin(draw)
    plugins.with_hook.side_effect = lambda hook: [plugin] if hook == "draw_tile" else []
    Path("plugins").mkdir()
    write_layout(
        Path("plugins", "tiles.cfg"),
        [Placement("calendar", TileSize.STRIP, edge=Edge.RIGHT)],
    )
    Image.new("RGB", (800, 480), "white").save(original, format="BMP")
    pipeline = make_pipeline()

    pipeline.convert(original, pipeline.target, PHOTO)

    # the photo is fitted beside the strip (5x3 cells of 160 px)
    assert magick.convert.call_args.args[2].margins == SafeMargins(right=160)
    with Image.open(pipeline.target) as shown:
        assert shown.getpixel((700, 100)) == (0, 0, 0)
        assert shown.getpixel((100, 100)) == (255, 255, 255)
    with Image.open(pipeline.clean) as clean:
        assert clean.getpixel((700, 100)) == (255, 255, 255)
    assert caplog.messages[-2:] == ["Drawing the tiles...", "Success!"]


@pytest.mark.parametrize("status", [200, 500])
def test_weather_tile_instead_of_the_stamp(
    make_pipeline: MakePipeline,
    original: Path,
    caplog: pytest.LogCaptureFixture,
    status: int,
) -> None:
    Path("plugins").mkdir()
    write_layout(
        Path("plugins", "tiles.cfg"),
        [Placement("epiframe.weather", TileSize.SMALL, column=4, row=0)],
    )
    Image.new("RGB", (800, 480), "white").save(original, format="BMP")
    pipeline = make_pipeline(
        show_weather="1", apikey="key", lat="53.2", lon="7.7", position="4"
    )

    with requests_mock.Mocker() as mocker:
        mocker.get(API_URL, json=WEATHER, status_code=status)
        mocker.get(FORECAST_URL, json=FORECAST)
        pipeline.convert(original, pipeline.target, PHOTO)

    assert "Putting weather stamp..." not in caplog.messages
    assert "Drawing the tiles..." in caplog.messages
    with Image.open(pipeline.target) as shown:
        tile = shown.convert("L").crop((640, 0, 800, 160))
        drawn = sum(tile.histogram()[:128]) > 0
    assert drawn is (status == 200)  # no weather: an empty tile


def test_no_tiles_no_drawing(
    make_pipeline: MakePipeline, original: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pipeline = make_pipeline()

    pipeline.convert(original, pipeline.target, PHOTO)

    assert "Drawing the tiles..." not in caplog.messages


def test_clean_file() -> None:
    assert clean_file(Path("/a/photo.bmp")) == Path("/a/clean_photo.bmp")


# ------------------------------------------------------------------- prepare


def test_prepare_converts(
    make_pipeline: MakePipeline,
    magick: MagicMock,
    original: Path,
) -> None:
    pipeline = make_pipeline()

    pipeline.prepare(original, PHOTO)

    assert pipeline.target.exists()
    magick.convert.assert_called_once()


def test_prepare_without_conversion(
    make_pipeline: MakePipeline,
    magick: MagicMock,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    pipeline = make_pipeline(convert="0")
    pipeline.clean.write_bytes(b"of the photo before")

    pipeline.prepare(original, PHOTO)

    assert not pipeline.clean.exists()  # no overlays on a photo shown as is

    assert pipeline.target.read_bytes() == original.read_bytes()
    magick.convert.assert_not_called()
    assert "Conversion disabled by the 'convert' setting" in caplog.text


# ---------------------------------------------------------------------- show


def test_show(
    make_pipeline: MakePipeline,
    display: MagicMock,
    original: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    make_pipeline().show(original)

    display.show.assert_called_once_with(original)
    assert caplog.messages == ["Sending to display...", "Success!"]


def test_show_needs_spi(make_pipeline: MakePipeline, display: MagicMock) -> None:
    with pytest.raises(UpdateError, match=re.escape(NO_SPI)):
        make_pipeline(spi=False).show(Path("photo.bmp"))

    display.show.assert_not_called()


def test_hdmi_needs_no_spi(make_pipeline: MakePipeline, display: MagicMock) -> None:
    make_pipeline(display_type="HDMI", spi=False).show(Path("a.bmp"))

    display.show.assert_called_once_with(Path("a.bmp"))


def test_display_error(make_pipeline: MakePipeline, display: MagicMock) -> None:
    display.show.side_effect = OSError("Can't start fbi")

    with pytest.raises(
        UpdateError, match="Error sending photo to display: Can't start fbi"
    ):
        make_pipeline().show(Path("photo.bmp"))


def test_postprocessors_get_the_whole_photo_and_the_margins(
    make_pipeline: MakePipeline, plugins: MagicMock, original: Path
) -> None:
    Image.new("RGB", (100, 80), "white").save(original, format="BMP")
    pipeline = make_pipeline(
        image_width="100",
        image_height="80",
        safe_margin_left="7",
        safe_margin_top="11",
        safe_margin_right="13",
        safe_margin_bottom="17",
    )
    seen = []

    def edit(photo: PhotoFile) -> None:
        with Image.open(photo.path) as source:
            seen.append((source.size, (photo.width, photo.height), photo.margins))

    plugins.with_hook.side_effect = lambda hook: (
        [make_plugin(postprocess_photo=edit)] if hook == "postprocess_photo" else []
    )
    pipeline.convert(original, pipeline.target, PHOTO)
    assert seen == [((100, 80), (100, 80), SafeMargins(7, 11, 13, 17))]


# ---------------------------------------------------------------- photo info

INFO = PhotoInfo(datetime(2024, 7, 14), "Paris, France", "A day by the river")


def test_prepare_keeps_the_info(make_pipeline: MakePipeline, original: Path) -> None:
    pipeline = make_pipeline()

    pipeline.prepare(original, PHOTO, INFO)
    assert pipeline.info_file == Path("info_photo.json")
    assert pipeline.stored_info() == INFO

    pipeline.prepare(original, PHOTO)
    assert not pipeline.info_file.exists()
    assert pipeline.stored_info() == PhotoInfo()


def test_info_stamp(
    make_pipeline: MakePipeline, original: Path, caplog: pytest.LogCaptureFixture
) -> None:
    pipeline = make_pipeline(show_photo_info="1", info_font_color="black")
    Image.new("RGB", (400, 200), "white").save(original, format="BMP")

    pipeline.prepare(original, PHOTO, INFO)

    assert caplog.messages[-2:] == ["Putting photo info stamp...", "Success!"]
    with Image.open(pipeline.target) as shown:
        gray = shown.convert("L")
        assert sum(gray.crop((0, 100, 200, 200)).histogram()[:128]) > 0  # left-bottom
        assert sum(gray.crop((0, 0, 400, 100)).histogram()[:128]) == 0


def dark(image: Image.Image, box: tuple[int, int, int, int]) -> int:
    return sum(image.convert("L").crop(box).histogram()[:128])


def test_info_stamp_on_each_photo_of_a_pair(
    make_pipeline: MakePipeline, original: Path
) -> None:
    pipeline = make_pipeline(
        show_photo_info="1", info_font_color="black", info_caption="1"
    )
    Image.new("RGB", (800, 480), "white").save(original, format="BMP")
    pair = replace(INFO, second=PhotoInfo(caption="Sanki"))

    pipeline.prepare(original, PHOTO, pair)

    with Image.open(pipeline.target) as shown:
        assert dark(shown, (0, 380, 396, 480)) > 0  # the first photo: its corner
        assert dark(shown, (404, 380, 600, 480)) > 0  # the second: its corner
        assert dark(shown, (600, 380, 800, 480)) == 0  # one short caption
        assert dark(shown, (0, 0, 800, 380)) == 0


def test_info_stamp_of_a_pair_only_on_the_photo_with_info(
    make_pipeline: MakePipeline, original: Path
) -> None:
    pipeline = make_pipeline(
        show_photo_info="1",
        info_font_color="black",
        info_position="3",
        info_caption="1",
    )
    Image.new("RGB", (800, 480), "white").save(original, format="BMP")

    pipeline.prepare(original, PHOTO, PhotoInfo(second=PhotoInfo(caption="Sanki")))

    with Image.open(pipeline.target) as shown:
        assert dark(shown, (0, 0, 404, 480)) == 0  # the first one has none
        assert dark(shown, (600, 380, 800, 480)) > 0


def test_info_stamp_of_a_pair_clear_of_the_weather(
    make_pipeline: MakePipeline, original: Path
) -> None:
    pipeline = make_pipeline(
        show_photo_info="1",
        info_font_color="black",
        info_position="3",
        info_place="1",
        show_weather="1",
        position="2",
        apikey="key",
        lat="53.2",
        lon="7.7",
        font_color="black",
    )
    Image.new("RGB", (800, 480), "white").save(original, format="BMP")
    long = PhotoInfo(place="A place with a long name " * 3)
    pair = replace(long, second=long)

    with requests_mock.Mocker() as mocker:
        mocker.get(API_URL, json=WEATHER)
        mocker.get(FORECAST_URL, json=FORECAST)
        pipeline.prepare(original, PHOTO, pair)

    with Image.open(pipeline.target) as shown:
        # the weather in the left corner, the first info shortened up to it
        end = MARGIN + stamp_width(Weather(21.4, "01d"), "metric", 20) + 3
        assert dark(shown, (end, 440, end + MARGIN, 480)) == 0
        assert dark(shown, (end + MARGIN, 440, 396, 480)) > 0


@pytest.mark.parametrize(
    ("entries", "info"),
    [
        ({}, INFO),
        ({"show_photo_info": "1"}, None),
        ({"show_photo_info": "1"}, PhotoInfo()),
    ],
)
def test_no_info_stamp(
    make_pipeline: MakePipeline,
    original: Path,
    caplog: pytest.LogCaptureFixture,
    entries: dict[str, str],
    info: PhotoInfo | None,
) -> None:
    pipeline = make_pipeline(**entries)

    pipeline.convert(original, pipeline.target, PHOTO, info=info)

    assert "Putting photo info stamp..." not in caplog.messages


def test_info_stamp_error_is_logged(
    make_pipeline: MakePipeline,
    original: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*arguments: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(info_stamp, "draw_stamp", broken)
    pipeline = make_pipeline(show_photo_info="1")

    pipeline.convert(original, pipeline.target, PHOTO, info=INFO)

    assert caplog.messages[-2:] == ["Putting photo info stamp...", "Fail! disk full"]
    assert pipeline.target.exists()


def test_info_tile_instead_of_the_stamp(
    make_pipeline: MakePipeline, original: Path, caplog: pytest.LogCaptureFixture
) -> None:
    Path("plugins").mkdir()
    write_layout(
        Path("plugins", "tiles.cfg"),
        [Placement("epiframe.photo_info", TileSize.WIDE, column=0, row=2)],
    )
    Image.new("RGB", (800, 480), "white").save(original, format="BMP")
    pipeline = make_pipeline(show_photo_info="1", info_position="4")

    pipeline.convert(original, pipeline.target, PHOTO, info=INFO)

    assert "Putting photo info stamp..." not in caplog.messages
    assert "Drawing the tiles..." in caplog.messages
    with Image.open(pipeline.target) as shown:
        tile = shown.convert("L").crop((0, 320, 320, 480))
        assert sum(tile.histogram()[:128]) > 0


def test_the_photo_in_its_area(
    make_pipeline: MakePipeline, magick: MagicMock, original: Path
) -> None:
    Path("plugins").mkdir()
    pipeline = make_pipeline(photo_area="right", photo_area_color="black")

    pipeline.convert(original, pipeline.target, PHOTO)

    settings = magick.convert.call_args.args[2]
    assert settings.margins == SafeMargins(left=320)
    assert settings.rest == "#000000"
    photo = pipeline._photo_file(pipeline.target, PHOTO, None)
    assert photo.margins == SafeMargins(320)
    assert photo.area == (480, 480)  # the photo area: the display less the left 320


def test_the_photo_size_without_the_strips_and_the_safe_margins(
    make_pipeline: MakePipeline,
) -> None:
    Path("plugins").mkdir()
    pipeline = make_pipeline(
        safe_margin_image="1", safe_margin_top="20", safe_margin_left="10"
    )

    assert pipeline.photo_size() == (790, 460)


def test_full_info(make_pipeline: MakePipeline, plugins: MagicMock) -> None:
    caption = make_plugin(preprocess_photo=None)
    plugins.with_hook.side_effect = lambda hook: [caption]
    pipeline = make_pipeline()
    assert not pipeline.full_info

    caption.photo_info = True
    assert pipeline.full_info
