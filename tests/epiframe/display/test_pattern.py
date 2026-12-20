import pytest
from PIL import Image

from epiframe.config.manager import ConfigManager
from epiframe.display import models
from epiframe.display.pattern import BARS, LINE, Pattern, pattern_image
from epiframe.processing.orientation import Orientation, SafeMargins

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
NO_MARGINS = SafeMargins()


def colors(image: Image.Image) -> set[tuple[int, int, int]]:
    found = image.convert("RGB").getcolors(image.width * image.height) or []
    return {color for _, color in found}  # type: ignore[misc]


@pytest.mark.parametrize(
    "orientation",
    [
        Orientation(),
        Orientation(turned=True),
        Orientation(horizontal=False, rotation=90),
        Orientation(horizontal=False, rotation=270),
    ],
)
def test_line_at_all_edges(config: ConfigManager, orientation: Orientation) -> None:
    pattern = Pattern.from_config(config)
    image = pattern_image(pattern, (800, 480), orientation, NO_MARGINS)
    assert image.size == (800, 480)
    for x in (*range(LINE), *range(800 - LINE, 800)):
        assert all(image.getpixel((x, y)) == BLACK for y in range(480))
    for y in (*range(LINE), *range(480 - LINE, 480)):
        assert all(image.getpixel((x, y)) == BLACK for x in range(800))
    assert image.getpixel((LINE, LINE)) == WHITE


@pytest.mark.parametrize("model", models.MODELS, ids=lambda model: model.key)
def test_only_the_colors_of_the_display(
    config: ConfigManager, model: models.Model
) -> None:
    model.apply(config)
    pattern = Pattern.from_config(config)
    image = pattern_image(pattern, model.size, Orientation(), NO_MARGINS)
    # also no gray edges of the texts: they would be dithered
    assert colors(image) == {color for _, color in pattern.bars}
    assert pattern.name == f"{model.maker} {model.name}"


def test_spectra_has_no_orange(config: ConfigManager) -> None:
    model = models.find("epd7in3e/800x480/7 colors")
    assert model is not None
    model.apply(config)
    names = [name for name, _ in Pattern.from_config(config).bars]
    assert names == ["black", "white", "red", "yellow", "green", "blue"]


def test_grays(config: ConfigManager) -> None:
    config.set("epaper_color", "4 grays")
    grays = [color for _, color in Pattern.from_config(config).bars]
    assert grays == [(0, 0, 0), (85, 85, 85), (170, 170, 170), (255, 255, 255)]


def test_hdmi_and_unknown_display(config: ConfigManager) -> None:
    config.set("display", "epd3in7")
    config.set("epaper_color", "Other")
    pattern = Pattern.from_config(config)
    assert (pattern.name, pattern.details) == ("epd3in7", "epd3in7, 800x480, Other")
    config.set("display_type", "HDMI")
    pattern = Pattern.from_config(config)
    assert (pattern.name, pattern.details) == ("HDMI", "800x480")


def test_safe_margins_keep_the_texts(config: ConfigManager) -> None:
    image = pattern_image(
        Pattern.from_config(config), (800, 480), Orientation(), SafeMargins(left=100)
    )
    assert colors(image.crop((LINE, LINE, 100, 480 - LINE))) == {WHITE}


@pytest.mark.parametrize(
    "margins",
    [
        SafeMargins(0, 30, 0, 30),
        SafeMargins(60, 0, 60, 0),
        SafeMargins(50, 0, 50, 0),
        SafeMargins(0, 60, 0, 60),
    ],
)
def test_no_room(margins: SafeMargins) -> None:
    pattern = Pattern("name", "details", BARS["7 colors"])
    image = pattern_image(pattern, (128, 80), Orientation(), margins)
    assert image.getpixel((0, 0)) == BLACK  # the line is there anyway
