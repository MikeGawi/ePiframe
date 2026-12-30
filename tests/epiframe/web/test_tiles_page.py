import base64
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from PIL import Image, ImageDraw

from epiframe.service.frame import Request, Trigger
from epiframe.tiles.layout import read_layout, write_layout
from epiframe.tiles.model import (
    AreaKind,
    Edge,
    PhotoArea,
    Placement,
    Tile,
    TileKind,
    TileOption,
    TileSize,
)
from epiframe.tiles.theme import ThemeName
from epiframe.web.app import WebUI
from tests.epiframe.web.conftest import MakeWeb
from tests.epiframe.web.test_pages import flashes

WEATHER = {"show_weather": "1", "position": "4"}


class Agenda:
    name = "Agenda"
    folder = "agenda"

    def implements(self, hook: str) -> bool:
        return hook != "tile_kinds"

    def tile_sizes(self) -> list[TileSize]:
        return [TileSize.LARGE, TileSize.STRIP, TileSize.CELLS]

    def draw_tile(self, tile: Tile) -> None:
        ImageDraw.Draw(tile.image).rectangle((0, 0, tile.width, tile.height), "black")


def no_tabs(value: str) -> None:
    if "\t" in value:
        raise ValueError("no tabs")


TEMPLATE = TileOption("template", "Template", "{weekday}", lines=True, check=no_tabs)
SHOWN = TileOption("shown", "Shown", "a", ["a", "b", "c"], multiple=True, help="Pick")
LOOK = TileOption("look", "Look", "plain", ["plain", "bold"])


class Info:
    """A plugin with tile kinds: a text (placed more than once) and a clock."""

    name = "Info"
    folder = "info"

    def implements(self, hook: str) -> bool:
        return True

    def tile_kinds(self) -> list[TileKind]:
        return [
            TileKind(
                "text", "Text", [TileSize.SMALL, TileSize.WIDE], [TEMPLATE, SHOWN, LOOK]
            ),
            TileKind("clock", "Clock", [TileSize.SMALL]),
        ]

    def draw_tile(self, tile: Tile) -> None:
        DRAWN.append(tile)


DRAWN: list[Tile] = []


@pytest.fixture
def web(make_web: MakeWeb, monkeypatch: pytest.MonkeyPatch) -> WebUI:
    web = make_web(**WEATHER)
    plugins = web.frame.plugins
    monkeypatch.setattr(
        plugins, "with_hook", lambda hook: [Agenda()] if hook == "draw_tile" else []
    )
    return web


@pytest.fixture
def kinds(web: WebUI, monkeypatch: pytest.MonkeyPatch) -> WebUI:
    """The page with the Info plugin too."""
    monkeypatch.setattr(
        web.frame.plugins,
        "with_hook",
        lambda hook: [Agenda(), Info()] if hook == "draw_tile" else [],
    )
    return web


def layout_file(web: WebUI) -> Path:
    return web.frame.plugins.directory / "tiles.cfg"


def preview(page: str) -> Image.Image:
    start = page.index("data:image/png;base64,") + len("data:image/png;base64,")
    data = base64.b64decode(page[start : page.index('"', start)])
    path = Path("preview.png")
    path.write_bytes(data)
    return Image.open(path).convert("RGB")


FORM = {
    "size-agenda": "strip",
    "edge-agenda": "right",
    "column-agenda": "1",
    "row-agenda": "1",
    "size-epiframe.weather": "small",
    "column-epiframe.weather": "1",
    "row-epiframe.weather": "1",
}


def test_page(client: FlaskClient) -> None:
    page = client.get("/plugins/tiles").text

    assert 'id="tile-agenda"' in page
    assert 'id="tile-epiframe-weather"' in page
    assert "5 &times; 3 cells of 160 px" in page
    assert preview(page).size == (800, 480)


def test_columns_and_rows_only_for_cells(client: FlaskClient) -> None:
    page = client.get("/plugins/tiles").text

    assert 'name="columns-agenda"' in page
    assert 'name="rows-agenda"' in page
    assert 'name="columns-epiframe.weather"' not in page  # no cells tile


def test_save_a_cells_tile(client: FlaskClient, web: WebUI) -> None:
    form = FORM | {
        "size-agenda": "cells",
        "column-agenda": "3",
        "row-agenda": "2",
        "columns-agenda": "3",
        "rows-agenda": "2",
        "action": "save",
    }

    response = client.post("/plugins/tiles", data=form)

    assert response.status_code == 302
    assert read_layout(layout_file(web))[0] == Placement(
        "agenda", TileSize.CELLS, 2, 1, columns=3, rows=2
    )
    page = client.get("/plugins/tiles").text
    assert '<option value="3" selected>3</option>' in page


def test_a_cells_tile_outside_the_grid(client: FlaskClient) -> None:
    form = FORM | {"size-agenda": "cells", "column-agenda": "4", "columns-agenda": "3"}

    page = client.post("/plugins/tiles", data=form | {"action": "save"}).text

    assert "3 x 2 cells" not in page
    assert "Agenda: 3 x 1 cells at column 4, row 1 is outside the grid" in page


def test_nothing_draws_tiles(make_web: MakeWeb) -> None:
    page = make_web().app.test_client().get("/plugins/tiles").text

    assert 'id="tiles-none"' in page


def test_preview_of_the_form_is_not_saved(client: FlaskClient, web: WebUI) -> None:
    page = client.post("/plugins/tiles", data=FORM | {"action": "preview"}).text

    assert "(not saved yet)" in page
    assert not layout_file(web).exists()
    image = preview(page)
    assert image.getpixel((720, 240)) == (0, 0, 0)  # the strip
    assert 'id="tiles-problems"' not in page


@pytest.mark.parametrize(
    ("before", "trigger"),
    [
        ([Placement("agenda", TileSize.STRIP, edge=Edge.RIGHT)], Trigger.OVERLAYS),
        # another theme of the strip: the photo stays as it is
        (
            [
                Placement(
                    "agenda", TileSize.STRIP, edge=Edge.RIGHT, theme=ThemeName.DARK
                )
            ],
            Trigger.OVERLAYS,
        ),
        ([], Trigger.REDISPLAY),  # a new strip: the photo is fitted again
    ],
)
def test_save(
    client: FlaskClient,
    web: WebUI,
    triggers: list[Request],
    before: list[Placement],
    trigger: Trigger,
) -> None:
    gone = Placement("moon", TileSize.SMALL, column=4, row=2)  # a plugin turned off
    layout_file(web).parent.mkdir(exist_ok=True)
    write_layout(layout_file(web), [*before, gone])

    response = client.post("/plugins/tiles", data=FORM | {"action": "save"})

    assert response.status_code == 302
    assert read_layout(layout_file(web)) == [
        Placement("agenda", TileSize.STRIP, edge=Edge.RIGHT),
        Placement("epiframe.weather", TileSize.SMALL),
        gone,
    ]
    assert triggers == [trigger]
    assert flashes(client)[0].startswith("Saved.")


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"edge-agenda": "left"}, "Weather overlaps Agenda"),
        ({"column-agenda": "x"}, "Agenda: wrong values"),
        ({"size-agenda": "large", "column-agenda": "5"}, "is outside the grid"),
    ],
)
def test_problems_are_not_saved(
    client: FlaskClient,
    web: WebUI,
    triggers: list[Request],
    changes: dict[str, str],
    problem: str,
) -> None:
    page = client.post("/plugins/tiles", data=FORM | changes | {"action": "save"}).text

    assert 'id="tiles-problems"' in page
    assert problem in page
    assert not layout_file(web).exists()
    assert triggers == []


def test_a_tile_with_its_own_theme(client: FlaskClient, web: WebUI) -> None:
    form = FORM | {"theme-epiframe.weather": "clear", "action": "save"}

    client.post("/plugins/tiles", data=form)

    assert read_layout(layout_file(web))[1] == Placement(
        "epiframe.weather", TileSize.SMALL, theme=ThemeName.CLEAR
    )
    page = client.get("/plugins/tiles").text
    assert '<option value="clear" selected>clear</option>' in page
    assert "as all (light)" in page


def test_no_tile_for_a_source(client: FlaskClient, web: WebUI) -> None:
    form = FORM | {"size-agenda": "", "action": "save"}

    client.post("/plugins/tiles", data=form)

    assert read_layout(layout_file(web)) == [
        Placement("epiframe.weather", TileSize.SMALL)
    ]


def test_saved_problems_are_shown(client: FlaskClient, web: WebUI) -> None:
    layout_file(web).parent.mkdir(exist_ok=True)
    write_layout(layout_file(web), [Placement("agenda", TileSize.SMALL)])

    page = client.get("/plugins/tiles").text

    assert "Left out on the frame:" in page
    assert "Agenda: no small tile" in page


AREA = {
    "area": "cells",
    "area-column": "2",
    "area-row": "1",
    "area-columns": "3",
    "area-rows": "2",
    "area-color": "black",
}


def test_the_photo_area_on_the_page(client: FlaskClient, web: WebUI) -> None:
    page = client.get("/plugins/tiles").text

    assert 'id="photo-area"' in page
    assert '<option value="whole" selected>whole</option>' in page
    assert '<option value="white" selected>white</option>' in page


def test_preview_of_the_photo_area(client: FlaskClient, web: WebUI) -> None:
    form = {"size-agenda": "", "action": "preview"} | AREA
    page = client.post("/plugins/tiles", data=form).text

    shown = preview(page)
    assert shown.getpixel((80, 400)) == (0, 0, 0)  # the rest in its color
    assert web.frame.config.get("photo_area") == "whole"
    assert '<option value="cells" selected>cells</option>' in page


def test_save_the_photo_area(
    client: FlaskClient, web: WebUI, triggers: list[Request]
) -> None:
    form = FORM | {"size-agenda": "", "action": "save"} | AREA

    response = client.post("/plugins/tiles", data=form)

    assert response.status_code == 302
    config = web.frame.saved_config()
    assert config.get("photo_area") == "cells"
    assert config.get("photo_area_cells") == "2,1,3,2"
    assert config.get("photo_area_color") == "black"
    assert PhotoArea.from_config(config) == PhotoArea(AreaKind.CELLS, 1, 0, 3, 2)
    assert triggers == [Trigger.REDISPLAY]  # the photo is fitted again
    assert flashes(client)[0] == (
        "Saved. The frame converts the photo again for its new place."
    )


def test_a_half_keeps_the_cells(client: FlaskClient, web: WebUI) -> None:
    form = {"area": "left", "action": "save"}

    client.post("/plugins/tiles", data=form)

    config = web.frame.saved_config()
    assert config.get("photo_area") == "left"
    assert config.get("photo_area_cells") == "1,1,3,2"


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"area-columns": "5"}, "photo area: outside the grid of 5 x 3 cells"),
        ({"area": "corner"}, "photo area: an unknown place"),
        ({"area-color": "pink"}, "photo area: an unknown color"),
    ],
)
def test_wrong_photo_area(
    client: FlaskClient,
    web: WebUI,
    triggers: list[Request],
    changes: dict[str, str],
    problem: str,
) -> None:
    form = {"action": "save"} | AREA | changes

    page = client.post("/plugins/tiles", data=form).text

    assert problem in page
    assert web.frame.saved_config().get("photo_area") == "whole"
    assert triggers == []


def test_photo_area_not_verified(
    client: FlaskClient, web: WebUI, triggers: list[Request]
) -> None:
    form = {"action": "save"} | AREA | {"area-row": "0"}

    page = client.post("/plugins/tiles", data=form).text

    assert "Not saved:" in page
    assert web.frame.config.get("photo_area") == "whole"  # nothing half-changed
    assert '<option value="1" selected>1</option>' in page  # the cells from 1
    assert not layout_file(web).exists()
    assert triggers == []


def test_photo_area_with_unsaved_settings(
    client: FlaskClient, web: WebUI, triggers: list[Request]
) -> None:
    web.frame.config.set("tile_theme", "dark")

    page = client.post("/plugins/tiles", data={"action": "save"} | AREA).text

    assert "Not saved:" in page
    assert web.frame.saved_config().get("photo_area") == "whole"
    assert triggers == []


TEXT = {
    "size-info/text": "small",
    "column-info/text": "1",
    "row-info/text": "1",
    "option-info/text-template": "{weekday}\r\n{date}",
    "option-info/text-shown": ["a", "c"],
    "option-info/text-look": "bold",
}


def test_page_with_kinds_of_tile(client: FlaskClient, kinds: WebUI) -> None:
    page = client.get("/plugins/tiles").text

    assert 'id="tile-info-text"' in page
    assert "Info: Text" in page
    assert 'id="tile-info-clock"' in page
    assert '<th scope="col">Settings</th>' in page
    assert 'name="option-info/text-template"' in page
    assert ">{weekday}</textarea>" in page
    assert 'name="option-info/text-shown" id="option-info/text-shown" multiple' in page
    assert "Pick" in page
    assert 'name="slots-info/text" value="1"' in page
    assert 'value="add:info/text"' in page
    assert 'value="add:info/clock"' not in page  # a clock has no settings


def test_page_without_settings_has_no_column(client: FlaskClient) -> None:
    assert "Settings</th>" not in client.get("/plugins/tiles").text


def test_add_a_tile(client: FlaskClient, kinds: WebUI) -> None:
    form = TEXT | {"slots-info/text": "1", "action": "add:info/text"}

    page = client.post("/plugins/tiles", data=form).text

    assert 'id="tile-info-text-2"' in page
    assert "Info: Text 2" in page
    assert 'name="size-info/text~2"' in page
    assert 'name="slots-info/text" value="2"' in page
    assert not layout_file(kinds).exists()  # only shown


def test_save_two_tiles_of_a_kind(client: FlaskClient, kinds: WebUI) -> None:
    second = {
        "slots-info/text": "2",
        "size-info/text~2": "wide",
        "column-info/text~2": "3",
        "row-info/text~2": "3",
        "option-info/text~2-template": "{time}",
        "option-info/text~2-look": "plain",
    }
    form = TEXT | second | {"action": "save"}

    response = client.post("/plugins/tiles", data=form)

    assert response.status_code == 302
    settings = (("template", "{weekday}\n{date}"), ("shown", "a,c"), ("look", "bold"))
    assert read_layout(layout_file(kinds)) == [
        Placement("info/text", TileSize.SMALL, settings=settings),
        Placement(
            "info/text",
            TileSize.WIDE,
            2,
            2,
            settings=(("template", "{time}"), ("shown", ""), ("look", "plain")),
        ),
    ]
    assert "[info/text 2]" in layout_file(kinds).read_text()
    page = client.get("/plugins/tiles").text
    assert 'id="tile-info-text-2"' in page
    assert ">{time}</textarea>" in page
    assert '<option value="c" selected>c</option>' in page


def test_wrong_settings_are_not_saved(client: FlaskClient, kinds: WebUI) -> None:
    form = TEXT | {
        "option-info/text-template": "a\tb",
        "option-info/text-look": "huge",
        "action": "save",
    }

    page = client.post("/plugins/tiles", data=form).text

    assert "Not saved:" in page
    assert "Info: Text: Template: no tabs" in page
    assert not layout_file(kinds).exists()


def test_a_wrong_number_of_tiles_is_one(client: FlaskClient, kinds: WebUI) -> None:
    form = TEXT | {"slots-info/text": "x", "size-info/text~2": "wide"}

    page = client.post("/plugins/tiles", data=form | {"action": "preview"}).text

    assert 'id="tile-info-text-2"' not in page


def test_the_tiles_of_a_kind_are_drawn_with_their_settings(
    client: FlaskClient, kinds: WebUI
) -> None:
    DRAWN.clear()

    client.post("/plugins/tiles", data=TEXT | {"action": "preview"})

    (tile,) = DRAWN
    assert tile.kind == "text"
    assert tile.settings == {
        "template": "{weekday}\n{date}",
        "shown": "a,c",
        "look": "bold",
    }
