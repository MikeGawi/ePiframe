from pathlib import Path

import pytest
from PIL import Image

from epiframe import fonts
from epiframe.processing.orientation import SafeMargins
from epiframe.temporary.message import (
    clean_text,
    draw_message,
    fitted,
    message_picture,
    wrap,
)
from epiframe.temporary.model import Layout
from epiframe.tiles.paint import ELLIPSIS, MIN_TEXT
from epiframe.tiles.theme import BLACK, WHITE, Palette, Theme, ThemeName
from tests.epiframe.tiles.test_compose import Config

GREEN = (0, 128, 0)
LONG = (
    "Pamiętajcie: jutro o 7:30 wyjazd na lotnisko, walizki spakowane wieczorem, "
    "paszporty w szufladzie przy drzwiach."
)


def theme(name: ThemeName) -> Theme:
    return Theme.make(name, Palette(BLACK, None))


def photo() -> Image.Image:
    return Image.new("RGB", (800, 480), GREEN)


def test_clean_text() -> None:
    assert clean_text(" Obiad 🍲 gotowy!\n\tZejdźcie‍ ") == "Obiad gotowy! Zejdźcie"
    assert clean_text("🍲🎉") == ""


def test_wrap() -> None:
    font = fonts.text_font(20)
    width = round(font.getlength("Obiad gotowy"))

    assert wrap("Obiad gotowy zejdźcie", font, width) == ["Obiad gotowy", "zejdźcie"]
    assert wrap("", font, width) == []


def test_wrap_keeps_a_one_letter_word_with_the_next() -> None:
    font = fonts.text_font(20)
    width = round(font.getlength("Dentysta o"))

    assert wrap("Dentysta o 18:00", font, width) == ["Dentysta", "o 18:00"]


def test_wrap_breaks_a_long_word() -> None:
    font = fonts.text_font(20)
    word = "Konstantynopolitańczykowianeczka"
    width = round(font.getlength(word[:10]))

    lines = wrap(f"ab {word}", font, width)

    assert lines[0] == "ab"
    assert "".join(lines[1:]) == word
    assert all(font.getlength(line) <= width for line in lines)
    assert wrap("abc", font, 1) == ["a", "b", "c"]  # not even one letter fits


def test_fitted_takes_the_largest_that_fits() -> None:
    font, lines = fitted("Hi", (400, 300), 100)

    assert font.size == 100
    assert lines == ["Hi"]


def test_fitted_shrinks_a_long_text() -> None:
    font, lines = fitted(LONG, (300, 200), 100)

    assert MIN_TEXT < font.size < 100
    assert " ".join(lines) == LONG
    assert all(font.getlength(line) <= 300 for line in lines)


def test_fitted_cuts_what_never_fits() -> None:
    font, lines = fitted(LONG * 3, (200, 40), 100)

    assert font.size == MIN_TEXT
    assert lines[-1].endswith(ELLIPSIS)
    assert all(font.getlength(line) <= 200 for line in lines)


def colors(image: Image.Image) -> set[object]:
    return {color for _, color in image.getcolors(1_000_000) or []}


@pytest.mark.parametrize(
    ("name", "ground", "ink"),
    [(ThemeName.LIGHT, WHITE, BLACK), (ThemeName.DARK, BLACK, WHITE)],
)
def test_screen(
    name: ThemeName, ground: tuple[int, int, int], ink: tuple[int, int, int]
) -> None:
    image = photo()

    draw_message(image, "Dinner is ready", Layout.SCREEN, theme(name), SafeMargins())

    assert image.getpixel((0, 0)) == ground
    assert image.getpixel((799, 479)) == ground
    assert GREEN not in colors(image)
    assert ink in colors(image)


def test_screen_within_the_safe_margins() -> None:
    image = photo()
    margins = SafeMargins(left=300)

    draw_message(image, "Dinner", Layout.SCREEN, theme(ThemeName.LIGHT), margins)

    assert colors(image.crop((0, 0, 300, 480))) == {WHITE}
    assert BLACK in colors(image.crop((300, 0, 800, 480)))


def test_clear_screen_keeps_the_photo() -> None:
    image = photo()

    draw_message(image, "Dinner", Layout.SCREEN, theme(ThemeName.CLEAR), SafeMargins())

    assert image.getpixel((0, 0)) == GREEN
    assert {WHITE, BLACK} <= colors(image)  # outlined text


def test_strip() -> None:
    image = photo()

    draw_message(image, "Dinner", Layout.STRIP, theme(ThemeName.LIGHT), SafeMargins())

    assert colors(image.crop((0, 0, 800, 330))) == {GREEN}  # the photo
    assert image.getpixel((400, 340)) == WHITE  # the card
    assert BLACK in colors(image.crop((0, 336, 800, 480)))


@pytest.mark.parametrize("mode", ["1", "P", "RGB"])
@pytest.mark.parametrize("horizontal", ["1", "0"])
def test_message_picture(tmp_path: Path, mode: str, horizontal: str) -> None:
    size = (800, 480) if horizontal == "1" else (480, 800)
    base = tmp_path / "clean_photo.bmp"
    if mode == "P":  # the palette of a red e-Paper
        stored = Image.new("P", size, 1)
        stored.putpalette([0, 0, 0, 255, 255, 255, 255, 0, 0])
    else:
        stored = Image.new(mode, size, "white")
    stored.save(base)
    target = tmp_path / "temporary_photo.bmp"

    message_picture(
        base, target, "Dinner", Layout.SCREEN, Config(horizontal=horizontal)
    )

    with Image.open(target) as picture:
        assert picture.mode == mode
        assert picture.size == size
        assert picture.convert("L").getextrema() == (0, 255)  # black text
