from pathlib import Path

import pytest

from epiframe import fonts


@pytest.mark.parametrize("path", [fonts.REGULAR, fonts.BOLD, fonts.WEATHER_ICONS])
def test_fonts_are_package_data(path: Path) -> None:
    assert fonts.FOLDER.joinpath("OFL.txt").is_file()
    assert path.is_file()


def test_text_fonts() -> None:
    regular, bold = fonts.text_font(20), fonts.text_font(20, bold=True)

    assert regular.getname() == ("Noto Sans", "SemiCondensed")
    assert bold.getname() == ("Noto Sans", "SemiCondensed Bold")
    assert fonts.text_font(20) is regular  # loaded once
    # the letters of the languages of the day names
    assert all(regular.getmask(letter).getbbox() for letter in "ąęłśżźćńóěřůčšžäöüßéñ")


def test_icon_font() -> None:
    assert fonts.icon_font(30).getmask("").getbbox()
