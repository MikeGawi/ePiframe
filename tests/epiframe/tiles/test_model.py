import pytest

from epiframe.tiles.model import Placement, TileKind, TileOption, TileSize, kind_key


def positive(value: str) -> None:
    if int(value) < 1:
        raise ValueError("at least 1")


def test_option_values() -> None:
    days = TileOption("days", "Days", "3", check=positive)
    look = TileOption("look", "Look", "plain", ["plain", "bold"])
    series = TileOption("series", "Series", "", ["rain", "wind"], multiple=True)

    assert (days.problem("2"), days.problem("0")) == ("", "at least 1")
    assert look.choices == ("plain", "bold")
    assert look.problem("huge") == "not one of plain, bold: huge"
    assert series.problem("rain,wind") == ""
    assert series.problem("") == ""
    assert series.problem("rain,snow,fog") == "not one of rain, wind: snow, fog"
    assert TileOption("text", "Text").problem("anything") == ""


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda: TileOption("Days", "Days"), "The setting 'Days' isn't a lowercase"),
        (lambda: TileOption("two words", "x"), "The setting 'two words' isn't"),
        (lambda: TileOption("look", "Look", "x", ["a"]), "The default of look: not"),
        (lambda: TileOption("n", "N", "0", check=positive), "The default of n: at"),
        (lambda: TileKind("Now", "Now", [TileSize.SMALL]), "The tile kind 'Now' isn't"),
        (lambda: TileKind("now", "Now", []), "The tile kind 'now' has no sizes"),
        (
            lambda: TileKind(
                "now", "Now", [TileSize.SMALL], [TileOption("a", "A")] * 2
            ),
            "The tile kind 'now' has a setting twice",
        ),
    ],
)
def test_wrong_options_and_kinds(make: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        make()  # type: ignore[operator]


def test_kind() -> None:
    kind = TileKind("days", "Days", ["strip", TileSize.CELLS])  # type: ignore[list-item]

    assert kind.sizes == (TileSize.STRIP, TileSize.CELLS)
    assert kind.options == ()
    assert kind_key("weather_ePiframe", "days") == "weather_ePiframe/days"


def test_placement_values() -> None:
    placement = Placement("info/text", TileSize.SMALL, settings=(("a", "1"), ("b", "")))

    assert placement.values == {"a": "1", "b": ""}
