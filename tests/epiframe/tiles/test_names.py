from datetime import date

import pytest

from epiframe.tiles import names

MONDAY = date(2026, 12, 14)


@pytest.mark.parametrize("code", list(names.LANGUAGES))
def test_every_language_is_complete(code: str) -> None:
    language = names.LANGUAGES[code]

    assert len(language.days) == len(language.short_days) == 7
    assert len(language.months) == len(language.short_months) == 12
    assert len(language.of_months) in {0, 12}
    assert language.today
    assert language.tomorrow


@pytest.mark.parametrize(
    ("code", "names_of_day", "month", "text", "weekday"),
    [
        ("en", ("Monday", "Mon"), "December", "14 December", "Monday, 14 December"),
        (
            "pl",
            ("poniedziałek", "pon"),
            "grudzień",
            "14 grudnia",
            "poniedziałek, 14 grudnia",
        ),
        ("de", ("Montag", "Mo"), "Dezember", "14. Dezember", "Montag, 14. Dezember"),
        ("fr", ("lundi", "lun"), "décembre", "14 décembre", "lundi 14 décembre"),
        (
            "es",
            ("lunes", "lun"),
            "diciembre",
            "14 de diciembre",
            "lunes, 14 de diciembre",
        ),
        ("cs", ("pondělí", "po"), "prosinec", "14. prosince", "pondělí 14. prosince"),
    ],
)
def test_names(
    code: str, names_of_day: tuple[str, str], month: str, text: str, weekday: str
) -> None:
    day, short = names_of_day
    assert names.day_name(MONDAY, code) == day
    assert names.day_name(MONDAY, code, short=True) == short
    assert names.month_name(MONDAY, code) == month
    assert names.date_text(MONDAY, code) == text
    assert names.date_text(MONDAY, code, weekday=True) == weekday


def test_short_month() -> None:
    assert names.month_name(date(2026, 9, 1), "en", short=True) == "Sep"


def test_unknown_language_is_english() -> None:
    assert names.day_name(MONDAY, "xx") == "Monday"


@pytest.mark.parametrize(
    ("day", "label"),
    [(MONDAY, "Dzisiaj"), (date(2026, 12, 15), "Jutro"), (date(2026, 12, 16), "śr")],
)
def test_day_label(day: date, label: str) -> None:
    assert names.day_label(day, MONDAY, "pl", short=True) == label
