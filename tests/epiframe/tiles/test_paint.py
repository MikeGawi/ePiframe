import pytest
from PIL import Image

from epiframe import fonts
from epiframe.tiles.model import Tile, TileSize
from epiframe.tiles.paint import ELLIPSIS, MIN_TEXT, Painter, shorten
from epiframe.tiles.theme import BLACK, RED, WHITE, Ink, Palette, Theme, ThemeName

GRAY_PHOTO = (128, 128, 128)


def painter(
    theme: ThemeName = ThemeName.LIGHT,
    accent: tuple[int, int, int] = RED,
    size: tuple[int, int] = (160, 160),
) -> Painter:
    image = Image.new("RGB", size, GRAY_PHOTO)
    made = Theme.make(theme, Palette(accent, None))
    return Painter(Tile(image, TileSize.SMALL, None, None, made))


def colors(paint: Painter, box: tuple[int, int, int, int] | None = None) -> set[object]:
    image = paint.tile.image.crop(box) if box else paint.tile.image
    return {color for _, color in image.getcolors(1 << 16) or []}


def test_sizes() -> None:
    paint = painter(size=(320, 160))

    assert paint.padding == 10  # 6 % of 160
    assert paint.inner == (10, 10, 310, 150)
    assert paint.scaled(0.25) == 40
    assert paint.scaled(0.01) == MIN_TEXT
    assert painter(size=(40, 40)).padding == 4


def test_picture_fills_its_box_and_is_kept() -> None:
    paint = painter()
    cover = Image.new("L", (300, 100), 40)  # cut to the square box

    paint.picture(cover, (10, 20, 60, 70))

    assert colors(paint, (10, 20, 60, 70)) == {(40, 40, 40)}
    assert paint.tile.image.getpixel((9, 20)) == GRAY_PHOTO
    assert paint.tile.pictures == [(10, 20, 60, 70)]


def test_light_card_has_a_border() -> None:
    paint = painter()

    paint.card()

    image = paint.tile.image
    assert image.getpixel((80, 80)) == WHITE
    assert image.getpixel((80, 0)) == BLACK
    assert image.getpixel((0, 0)) == GRAY_PHOTO  # a rounded corner


def test_dark_card() -> None:
    paint = painter(ThemeName.DARK)

    paint.card()

    assert paint.tile.image.getpixel((80, 0)) == BLACK
    assert paint.tile.image.getpixel((80, 80)) == BLACK


def test_clear_has_no_card() -> None:
    paint = painter(ThemeName.CLEAR)

    paint.card()

    assert colors(paint) == {GRAY_PHOTO}


def test_clear_text_is_outlined() -> None:
    paint = painter(ThemeName.CLEAR)

    box = paint.text((10, 10), "Today", 30)

    assert {WHITE, BLACK} <= colors(paint, box)


def test_text_on_a_card_is_not_outlined() -> None:
    paint = painter()
    paint.card()

    box = paint.text((80, 80), "Today", 30, bold=True, ink=Ink.ACCENT, anchor="mm")

    assert RED in colors(paint, box)
    assert BLACK not in colors(paint, (box[0] + 2, box[1] + 2, box[2] - 2, box[3] - 2))


def test_fit_takes_the_biggest_size() -> None:
    paint = painter()

    size = paint.fit((0, 0, 160, 40), "12:34")

    assert 25 < size <= 40


def test_fit_largest_and_left() -> None:
    paint = painter()

    assert paint.fit((0, 0, 160, 40), "12:34", largest=20, center=False) == 20
    assert colors(paint, (0, 0, 5, 40)) != {GRAY_PHOTO}  # from the left edge


def test_fit_shortens_what_doesnt_fit() -> None:
    paint = painter()

    size = paint.fit((0, 0, 60, 30), "A very long name of an event")

    assert size == MIN_TEXT
    assert colors(paint, (60, 0, 160, 30)) == {GRAY_PHOTO}


def test_lines() -> None:
    paint = painter()
    texts = ["one", "two", "three", "four", "five", "six", "seven", "eight"]

    drawn = paint.lines((0, 0, 160, 100), texts, 20)

    assert drawn == 4  # 20 px + 20 % between them
    assert colors(paint, (0, 100, 160, 160)) == {GRAY_PHOTO}
    assert paint.lines((0, 0, 160, 100), texts[:2], 20) == 2
    assert paint.lines((0, 0, 160, 5), texts, 20) == 0


def test_badge() -> None:
    paint = painter()

    box = paint.badge((20, 20), "3", 20)

    assert box[0] < 20  # the pill around the text
    assert {RED, WHITE} <= colors(paint, box)  # white text on red


def test_badge_that_cant_be_seen_takes_the_text_color() -> None:
    paint = painter(ThemeName.DARK, accent=BLACK)
    paint.card()

    box = paint.badge((20, 20), "now", 20, ink=Ink.ACCENT)

    assert WHITE in colors(paint, box)  # a white pill, black text


@pytest.mark.parametrize("ink", [Ink.TEXT, Ink.MUTED])
def test_badge_inks(ink: Ink) -> None:
    paint = painter()

    box = paint.badge((20, 20), "3", 20, ink=ink)

    assert BLACK in colors(paint, box)


def test_icon() -> None:
    paint = painter()

    box = paint.icon((80, 80), "", 50)

    assert box[0] < 80 < box[2]
    assert BLACK in colors(paint, box)


def test_shorten() -> None:
    font = fonts.text_font(20)

    assert shorten("short", font, 200) == "short"
    shortened = shorten("a much longer text than this", font, 100)
    assert shortened.endswith(ELLIPSIS)
    assert font.getlength(shortened) <= 100
    assert shorten("long", font, 1) == ELLIPSIS
