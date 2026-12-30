from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

from epiframe.config.manager import ConfigManager
from epiframe.config.property import ConfigError
from epiframe.photos.info import PhotoInfo, info_file
from epiframe.processing.imagemagick import ImageMagickError
from epiframe.tiles.compose import FrameTiles
from epiframe.tiles.layout import write_layout
from epiframe.tiles.model import Edge, Placement, Tile, TileSize
from epiframe.tiles.preview import SAMPLE_WEATHER
from epiframe.update import UpdateError
from epiframe.update import preview as module
from epiframe.update.preview import (
    DEFAULT_KEYS,
    FRAME_KEY,
    HDMI_KEY,
    STAMPS_OFF,
    OnePlugin,
    Overlaid,
    PreviewPipeline,
    Target,
    file_name,
    find,
    frame_photo,
    panel_colors,
    preview_pipeline,
    preview_png,
    sample_photo,
    targets,
    unknown,
    write_previews,
)
from tests.epiframe.update.conftest import MakeConfig, make_plugin

SMALL = "epd2in13_V4/250x122/BW"
RED = "epd7in5b_V2/800x480/BW+Red"
WEATHER = {"show_weather": "1", "position": "4"}
WEATHER_TILE = Placement("epiframe.weather", TileSize.SMALL, column=4, row=2)


@pytest.fixture(autouse=True)
def fake_magick(magick: MagicMock, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.setattr(module, "ImageMagick", lambda binary: magick)
    return magick


def target(key: str) -> Target:
    return find([key])[0]


def colors_of(png: bytes, folder: Path) -> set[tuple[int, int, int]]:
    file = folder / "shown.png"
    file.write_bytes(png)
    with Image.open(file) as image:
        found = image.convert("RGB").getcolors(1 << 20) or []
    return {(rgb[0], rgb[1], rgb[2]) for _, rgb in found if isinstance(rgb, tuple)}


def size_of(png: bytes, folder: Path) -> tuple[int, int]:
    file = folder / "shown.png"
    file.write_bytes(png)
    with Image.open(file) as image:
        return image.size


# ------------------------------------------------------------------- targets


def test_targets() -> None:
    found = targets()
    keys = [one.key for one in found]

    assert keys[0] == FRAME_KEY
    assert found[0].values == {}
    assert keys[-1] == HDMI_KEY
    assert len(set(keys)) == len(keys)
    assert set(DEFAULT_KEYS) <= set(keys)
    assert "epd7in5_V2/800x480/4 grays" in keys  # a panel with the 4-gray mode
    assert "epd7in5b_V2/800x480/4 grays" not in keys


def test_target_of_a_model() -> None:
    shown = target("epd7in5_V2/800x480/4 grays")

    assert shown.label == 'Waveshare 7.5" V2, 4 grays, 800x480 (epd7in5_V2)'
    assert shown.values == {
        "display_type": "SPI",
        "epaper_type": "Waveshare",
        "display": "epd7in5_V2",
        "epaper_color": "4 grays",
        "image_width": "800",
        "image_height": "480",
        "safe_margin_left": "0",
        "safe_margin_top": "0",
        "safe_margin_right": "0",
        "safe_margin_bottom": "0",
    }


def test_hdmi_target() -> None:
    shown = target(HDMI_KEY)

    assert shown.label == "HDMI, 1280x720"
    assert shown.values["display_type"] == "HDMI"
    assert (shown.values["image_width"], shown.values["image_height"]) == (
        "1280",
        "720",
    )


def test_find() -> None:
    assert [one.key for one in find([])] == [
        one.key for one in targets() if one.key in DEFAULT_KEYS
    ]
    assert [one.key for one in find([HDMI_KEY, "nope", SMALL])] == [SMALL, HDMI_KEY]
    assert unknown([SMALL, "nope", "frame"]) == ["nope"]


def test_file_name() -> None:
    assert file_name(target(RED)) == "preview-epd7in5b-V2-800x480-BW-Red.png"
    assert file_name(target("epd7in3f/800x480/7 colors")) == (
        "preview-epd7in3f-800x480-7-colors.png"
    )
    assert file_name(target(FRAME_KEY)) == "preview-frame.png"


# ------------------------------------------------------------- the settings


def test_overlaid(config: ConfigManager) -> None:
    overlaid = Overlaid(config, {"image_width": "250", "display": "epd2in13_V4"})

    assert overlaid.get("display") == "epd2in13_V4"
    assert overlaid.getint("image_width") == 250
    assert overlaid.get("image_height") == config.get("image_height")
    assert overlaid.getint("image_height") == config.getint("image_height")
    assert config.get("display") != "epd2in13_V4"  # nothing changed


def test_overlaid_wrong_number(config: ConfigManager) -> None:
    with pytest.raises(ConfigError, match="Error parsing image_width"):
        Overlaid(config, {"image_width": "wide"}).getint("image_width")


def test_one_plugin(plugins: MagicMock) -> None:
    clock, agenda = make_plugin("Clock", draw_tile=None), make_plugin("Agenda")
    plugins.with_hook.side_effect = lambda hook: [clock, agenda]

    one = OnePlugin(plugins, "agenda")

    assert one.with_hook("draw_tile") == [agenda]
    plugins.with_hook.assert_called_with("draw_tile")
    assert one.directory == plugins.directory


@pytest.mark.parametrize(
    ("key", "colors"),
    [
        ("epd7in5_V2/800x480/BW", [(0, 0, 0), (255, 255, 255)]),
        (RED, [(0, 0, 0), (255, 255, 255), (255, 0, 0)]),
        ("epd7in5_V2/800x480/4 grays", [(0, 0, 0), (85,) * 3, (170,) * 3, (255,) * 3]),
        ("epd7in3f/800x480/7 colors", 7),
        ("epd7in3e/800x480/7 colors", 6),  # Spectra 6: no orange
        (HDMI_KEY, []),
    ],
)
def test_panel_colors(
    config: ConfigManager, key: str, colors: list[tuple[int, ...]] | int
) -> None:
    found = panel_colors(Overlaid(config, target(key).values))

    if isinstance(colors, int):
        assert len(found) == colors
    else:
        assert found == colors


def test_panel_colors_other(config: ConfigManager) -> None:
    assert panel_colors(Overlaid(config, {"epaper_color": "Other"})) == []


# ------------------------------------------------------------- the pipeline


def test_preview_pipeline(config: ConfigManager, plugins: MagicMock) -> None:
    pipeline = preview_pipeline(config, plugins, target(SMALL))

    assert isinstance(pipeline, PreviewPipeline)
    assert pipeline.plugins is plugins
    assert pipeline.config.get("display") == "epd2in13_V4"
    assert pipeline.config.get("show_weather") == config.get("show_weather")


def test_preview_pipeline_of_one_plugin(
    make_config: MakeConfig, plugins: MagicMock
) -> None:
    config = make_config(**WEATHER, show_photo_info="1")

    pipeline = preview_pipeline(config, plugins, target(SMALL), "clock")

    assert isinstance(pipeline.plugins, OnePlugin)
    assert pipeline.plugins.folder == "clock"
    for name, value in STAMPS_OFF.items():
        assert pipeline.config.get(name) == value


def test_sample_weather(make_config: MakeConfig, plugins: MagicMock) -> None:
    shown = preview_pipeline(make_config(**WEATHER), plugins, target(SMALL))
    off = preview_pipeline(make_config(show_weather="0"), plugins, target(SMALL))

    assert shown._weather() is SAMPLE_WEATHER
    assert off._weather() is None


def test_problems_of_a_smaller_display(
    make_config: MakeConfig, plugins: MagicMock
) -> None:
    config = make_config(**WEATHER)
    write_layout(Path("plugins/tiles.cfg"), [WEATHER_TILE])

    big = preview_pipeline(config, plugins, target(FRAME_KEY))
    small = preview_pipeline(config, plugins, target(SMALL))

    assert big.problems(None) == []
    assert big.tiles(SAMPLE_WEATHER).placements == [WEATHER_TILE]
    assert len(small.problems(None)) == 1
    assert "outside the grid" in small.problems(None)[0]


def test_tiles_not_offered_are_left_out_quietly(
    make_config: MakeConfig, plugins: MagicMock
) -> None:
    """A tile of another plugin or of a stamp turned off: no problem."""
    config = make_config(show_weather="0")
    agenda = Placement("agenda", TileSize.STRIP, edge=Edge.TOP)
    write_layout(Path("plugins/tiles.cfg"), [WEATHER_TILE, agenda])

    pipeline = preview_pipeline(config, plugins, target(FRAME_KEY))

    assert pipeline.problems(None) == []
    assert pipeline.tiles().layout == []


def test_preview_of_the_sample(
    config: ConfigManager, plugins: MagicMock, magick: MagicMock, tmp_path: Path
) -> None:
    pipeline = preview_pipeline(config, plugins, target(RED))

    png = preview_png(pipeline, None, None)

    assert size_of(png, tmp_path) == module.SAMPLE_SIZE  # the fake keeps the size
    assert colors_of(png, tmp_path) <= {(0, 0, 0), (255, 255, 255), (255, 0, 0)}
    source = Path(magick.convert.call_args.args[0])
    assert source.name == "sample.jpg"
    assert not source.exists()  # in a temporary folder
    assert magick.convert.call_args.args[3] is None  # no thumbnails


def test_preview_of_the_photo_upright(
    make_config: MakeConfig,
    plugins: MagicMock,
    magick: MagicMock,
    tmp_path: Path,
) -> None:
    config = make_config(horizontal="0")
    photo = tmp_path / "original.png"
    Image.new("RGB", (480, 800), (10, 200, 30)).save(photo)
    pipeline = preview_pipeline(config, plugins, target(HDMI_KEY))

    png = preview_png(pipeline, photo, None)

    assert size_of(png, tmp_path) == (800, 480)  # the fake keeps the size
    assert colors_of(png, tmp_path) == {(10, 200, 30)}  # HDMI: as converted
    source = Path(magick.convert.call_args.args[0])
    assert source.name == "original.png"
    assert source.parent != tmp_path  # a copy: the plugins edit it


def test_preview_with_the_info_of_the_photo(
    make_config: MakeConfig,
    plugins: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = make_config(show_photo_info="1", info_position="4", info_place="1")
    write_layout(
        Path("plugins/tiles.cfg"),
        [Placement("epiframe.photo_info", TileSize.STRIP, edge=Edge.BOTTOM)],
    )
    photo = tmp_path / "original.png"
    Image.new("RGB", (800, 480), "white").save(photo)
    pipeline = preview_pipeline(config, plugins, target(FRAME_KEY))
    lines: list[list[str]] = []
    original = pipeline.tiles

    def tiles(weather: object = None, info: list[str] | None = None) -> FrameTiles:
        lines.append(info or [])
        return original(None, info)

    monkeypatch.setattr(pipeline, "tiles", tiles)

    preview_png(pipeline, photo, PhotoInfo(None, "Kraków"))
    of_the_photo = lines.pop()  # the tiles drawn (the last: after the conversion)
    preview_png(pipeline, None, PhotoInfo(None, "Kraków"))

    assert of_the_photo == ["Kraków"]
    assert lines[-1] == ["14 July 2024", "Paris, France"]  # the date and the place: on


def test_failed_conversion(
    config: ConfigManager, plugins: MagicMock, magick: MagicMock
) -> None:
    magick.convert.side_effect = ImageMagickError("broken")

    with pytest.raises(UpdateError, match="broken"):
        preview_png(preview_pipeline(config, plugins, target(SMALL)), None, None)


def test_preview_draws_the_tiles(
    make_config: MakeConfig, plugins: MagicMock, tmp_path: Path
) -> None:
    def draw(tile: Tile) -> None:
        tile.image.paste((255, 0, 0), (0, 0, *tile.image.size))

    clock = make_plugin("Clock", draw_tile=draw, tile_sizes=[TileSize.SMALL])
    plugins.with_hook.side_effect = lambda hook: [clock] if hook == "draw_tile" else []
    write_layout(
        Path("plugins/tiles.cfg"), [Placement("clock", TileSize.SMALL, column=0)]
    )
    photo = tmp_path / "original.png"
    Image.new("RGB", (800, 480), "white").save(photo)

    png = preview_png(
        preview_pipeline(make_config(), plugins, target(RED), "clock"), photo, None
    )

    assert (255, 0, 0) in colors_of(png, tmp_path)


# ------------------------------------------------------------- the command


def test_frame_photo(make_config: MakeConfig, tmp_path: Path) -> None:
    config = make_config(photo_convert_path=str(tmp_path / "frame"))
    (tmp_path / "frame").mkdir()

    assert frame_photo(config) == (None, PhotoInfo())

    original = tmp_path / "frame" / f"{config.get('photo_download_name')}.jpg"
    original.write_bytes(b"photo")
    info = PhotoInfo(None, "Kraków")
    info.write(info_file(tmp_path / "frame" / config.get("photo_convert_filename")))

    assert frame_photo(config) == (original, info)


def test_write_previews(
    make_config: MakeConfig, plugins: MagicMock, magick: MagicMock, tmp_path: Path
) -> None:
    config = make_config(**WEATHER)
    write_layout(Path("plugins/tiles.cfg"), [WEATHER_TILE])

    written = write_previews(config, plugins, tmp_path / "out", [SMALL, FRAME_KEY])

    files = [file for file, _ in written]
    assert files == [
        tmp_path / "out" / "preview-frame.png",
        tmp_path / "out" / "preview-epd2in13-V4-250x122-BW.png",
    ]
    assert all(file.is_file() for file in files)
    assert written[0][1] == []
    assert "outside the grid" in written[1][1][0]
    assert Path(magick.convert.call_args.args[0]).name == "sample.jpg"  # no photo


def test_write_previews_of_the_photo(
    make_config: MakeConfig, plugins: MagicMock, magick: MagicMock, tmp_path: Path
) -> None:
    config = make_config()
    Image.new("RGB", (8, 8)).save(Path(f"{config.get('photo_download_name')}.png"))

    write_previews(config, plugins, tmp_path / "out", [SMALL])
    taken = Path(magick.convert.call_args.args[0]).name
    write_previews(config, plugins, tmp_path / "out", [SMALL], sample=True)

    assert taken == "original.png"
    assert Path(magick.convert.call_args.args[0]).name == "sample.jpg"


def test_write_previews_unknown(
    config: ConfigManager, plugins: MagicMock, tmp_path: Path
) -> None:
    with pytest.raises(UpdateError, match=r"Unknown display: nope \(see --list\)"):
        write_previews(config, plugins, tmp_path, [SMALL, "nope"])


def test_sample_photo() -> None:
    image = sample_photo((300, 200))

    assert image.size == (300, 200)
    assert image.mode == "RGB"
    assert len(image.getcolors(1 << 16) or []) > 10
