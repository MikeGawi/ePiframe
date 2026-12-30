import logging
from pathlib import Path
from typing import Any

import pytest
from flask.testing import FlaskClient
from markupsafe import escape
from PIL import Image

from epiframe.processing.imagemagick import ImageMagickError
from epiframe.tiles.layout import write_layout
from epiframe.tiles.model import Placement, TileSize
from epiframe.update import preview as module
from epiframe.update.preview import DEFAULT_KEYS, find
from epiframe.web.app import WebUI
from tests.epiframe.web.conftest import MakeWeb

SMALL = "epd2in13_V4/250x122/BW"
WEATHER = {"show_weather": "1", "position": "4"}


class FakeMagick:
    """ImageMagick that copies the photo as the conversion."""

    failing = False

    def __init__(self, binary: str) -> None:
        self.binary = binary

    def convert(self, source: str, target: str, *arguments: Any) -> None:
        if self.failing:
            raise ImageMagickError("broken photo")
        Path(target).write_bytes(Path(source.removesuffix("[0]")).read_bytes())


class Agenda:
    name = "Agenda"
    folder = "agenda"

    def implements(self, hook: str) -> bool:
        return False


@pytest.fixture(autouse=True)
def fake_magick(monkeypatch: pytest.MonkeyPatch) -> type[FakeMagick]:
    monkeypatch.setattr(module, "ImageMagick", FakeMagick)
    monkeypatch.setattr(FakeMagick, "failing", False)
    return FakeMagick


@pytest.fixture
def web(make_web: MakeWeb) -> WebUI:
    return make_web(**WEATHER)


def photo_of_the_frame(web: WebUI) -> Path:
    path = web.frame.path("photo_download_name").with_suffix(".png")
    Image.new("RGB", (800, 480), (10, 200, 30)).save(path)
    return path


def test_page(client: FlaskClient) -> None:
    page = client.get("/plugins/preview").text

    for target in find(list(DEFAULT_KEYS)):
        assert f'<figcaption class="fw-semibold mb-1">{escape(target.label)}' in page
        assert f'value="{target.key}" id="display-{target.key}" checked>' in page
    assert page.count(" checked>") == len(DEFAULT_KEYS)
    assert "/plugins/preview/image?display=frame&amp;plugin=&amp;photo=sample" in page
    assert "The photo of the frame" not in page  # no photo yet
    assert 'class="nav-link active" href="/plugins/preview"' in page
    assert "Left out:" not in page
    usual, everything = page.index("One of each kind"), page.index("All displays")
    assert usual < page.index('value="hdmi/1280x720"') < everything
    assert everything < page.index('value="epd1in02/128x80/BW"')


def test_page_with_the_photo_of_the_frame(client: FlaskClient, web: WebUI) -> None:
    photo_of_the_frame(web)

    page = client.get("/plugins/preview").text
    sample = client.get("/plugins/preview?photo=sample").text

    assert '<option value="frame" selected>The photo of the frame</option>' in page
    assert "photo=frame" in page
    assert '<option value="sample" selected>A sample photo</option>' in sample
    assert "photo=sample" in sample


def test_page_chosen(
    client: FlaskClient, web: WebUI, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(web.frame.plugins, "enabled", lambda: [Agenda()])

    page = client.get(f"/plugins/preview?display={SMALL}&plugin=agenda").text
    other = client.get(f"/plugins/preview?display={SMALL}&plugin=nope").text

    assert page.count("<figure") == 1
    assert page.count(" checked>") == 1
    assert '<option value="agenda" selected>Only Agenda</option>' in page
    assert "plugin=agenda" in page
    assert '<option value="agenda">Only Agenda</option>' in other  # not enabled
    assert "plugin=&amp;" in other


def test_page_lists_the_tiles_left_out(client: FlaskClient, web: WebUI) -> None:
    write_layout(
        web.frame.plugins.directory / "tiles.cfg",
        [Placement("epiframe.weather", TileSize.SMALL, column=4, row=2)],
    )

    page = client.get(f"/plugins/preview?display=frame&display={SMALL}").text

    assert page.count("Left out:") == 1
    assert "outside the grid" in page


def test_image(client: FlaskClient) -> None:
    response = client.get(f"/plugins/preview/image?display={SMALL}&photo=sample")

    assert response.status_code == 200
    assert response.mimetype == "image/png"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.data.startswith(b"\x89PNG")


def test_image_of_the_photo(client: FlaskClient, web: WebUI, tmp_path: Path) -> None:
    photo_of_the_frame(web)

    data = client.get("/plugins/preview/image?display=hdmi/1280x720").data

    file = tmp_path / "shown.png"
    file.write_bytes(data)
    with Image.open(file) as image:
        assert image.size == (800, 480)  # the fake keeps the size
        assert image.getpixel((0, 0)) == (10, 200, 30)


def test_image_of_an_unknown_display(client: FlaskClient) -> None:
    for query in ("display=nope", ""):
        response = client.get(f"/plugins/preview/image?{query}")

        assert response.status_code == 404
        assert response.text == "Unknown display"


def test_failed_image(
    client: FlaskClient,
    fake_magick: type[FakeMagick],
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_magick.failing = True
    caplog.set_level(logging.ERROR, logger="epiframe")

    response = client.get(f"/plugins/preview/image?display={SMALL}")

    assert response.status_code == 500
    assert "broken photo" in response.text
    assert 'Preview of Waveshare 2.13" V4' in caplog.text


def test_tabs_of_the_plugin_pages(client: FlaskClient) -> None:
    for url in ("/plugins/tiles", "/plugins/install"):
        assert 'href="/plugins/preview"' in client.get(url).text
