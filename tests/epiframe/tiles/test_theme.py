import pytest

from epiframe.tiles.theme import (
    BLACK,
    DARK_GRAY,
    LIGHT_GRAY,
    RED,
    SCREEN,
    WHITE,
    YELLOW,
    Ink,
    Palette,
    Theme,
    ThemeName,
    readable,
    text_on,
)


class Config:
    def __init__(
        self, color: str = "BW", kind: str = "SPI", theme: str = "light"
    ) -> None:
        self.values = {"epaper_color": color, "display_type": kind, "tile_theme": theme}

    def get(self, name: str) -> str:
        return self.values[name]


@pytest.mark.parametrize(
    ("color", "kind", "accent", "grays"),
    [
        ("BW", "SPI", BLACK, None),
        ("BW+Red", "SPI", RED, None),
        ("bw+yellow", "SPI", YELLOW, None),
        ("4 grays", "SPI", DARK_GRAY, (DARK_GRAY, LIGHT_GRAY)),
        ("7 colors", "SPI", RED, None),
        ("Other", "SPI", SCREEN.accent, SCREEN.grays),
        ("BW", "HDMI", SCREEN.accent, SCREEN.grays),
    ],
)
def test_palette_of_the_display(
    color: str, kind: str, accent: tuple[int, ...], grays: object
) -> None:
    assert Palette.from_config(Config(color, kind)) == Palette(accent, grays)  # type: ignore[arg-type]


def test_themes() -> None:
    palette = Palette(RED, (DARK_GRAY, LIGHT_GRAY))

    light = Theme.make(ThemeName.LIGHT, palette)
    dark = Theme.make(ThemeName.DARK, palette)
    clear = Theme.make(ThemeName.CLEAR, palette)

    assert (light.text, light.muted, light.background, light.outline) == (
        BLACK,
        DARK_GRAY,
        WHITE,
        BLACK,
    )
    assert (dark.text, dark.muted, dark.background, dark.outline) == (
        WHITE,
        LIGHT_GRAY,
        BLACK,
        None,
    )
    assert (clear.text, clear.muted, clear.background, clear.outline) == (
        WHITE,
        WHITE,
        None,
        BLACK,
    )


def test_without_grays_the_second_text_is_the_text() -> None:
    assert Theme.make(ThemeName.LIGHT, Palette(RED, None)).muted == BLACK
    assert Theme.make(ThemeName.DARK, Palette(RED, None)).muted == WHITE


def test_from_config() -> None:
    assert Theme.from_config(Config(theme="dark")).name is ThemeName.DARK
    assert Theme.from_config(Config(theme="")).name is ThemeName.LIGHT
    chosen = Theme.from_config(Config("BW+Red", theme="dark"), ThemeName.CLEAR)
    assert (chosen.name, chosen.accent) == (ThemeName.CLEAR, RED)


@pytest.mark.parametrize(
    ("palette", "theme", "accent"),
    [
        (Palette(RED, None), ThemeName.LIGHT, RED),
        (Palette(YELLOW, None), ThemeName.LIGHT, BLACK),  # yellow on white
        (Palette(YELLOW, None), ThemeName.DARK, YELLOW),
        (Palette(BLACK, None), ThemeName.DARK, WHITE),  # black on black
        (Palette(BLACK, None), ThemeName.CLEAR, WHITE),  # on its black outline
    ],
)
def test_an_accent_that_cant_be_read_is_the_text(
    palette: Palette, theme: ThemeName, accent: tuple[int, int, int]
) -> None:
    made = Theme.make(theme, palette)

    assert made.ink(Ink.ACCENT) == accent
    assert made.ink(Ink.TEXT) == made.text


def test_readable() -> None:
    assert readable(BLACK, WHITE)
    assert not readable(YELLOW, WHITE)
    assert text_on(YELLOW) == BLACK
    assert text_on(RED) == WHITE
