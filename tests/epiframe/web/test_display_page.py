from http import HTTPStatus

import pytest
from flask.testing import FlaskClient

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.service.frame import Frame, Request, Trigger
from tests.epiframe.web.conftest import MakeWeb

URL = "/choose-display"
INKY = "what/400x300/BW+Red"
INKY_SETTINGS = {
    "epaper_type": "Pimoroni",
    "display": "what",
    "epaper_color": "BW+Red",
    "image_width": "400",
    "image_height": "300",
}


def saved(frame: Frame) -> ConfigManager:
    return ConfigManager(frame.config.path, paths.CONFIG_FILE_DEFAULT)


def test_page(client: FlaskClient) -> None:
    page = client.get(URL).text
    assert 'value="epd7in5_V2/800x480/BW" selected' in page
    assert page.count(" selected") == 1
    assert '<optgroup label="Pimoroni">' in page
    assert "alert-warning" not in page
    assert "not saved" not in page


def test_link_in_the_settings(client: FlaskClient) -> None:
    page = client.get("/settings/Display").text
    assert 'id="choose-display"' in page
    assert "Waveshare 7.5&#34; V2, black and white" in page
    assert 'id="choose-display"' not in client.get("/settings/General").text


def test_settings_that_do_not_fit(make_web: MakeWeb) -> None:
    page = make_web(image_width="640").app.test_client().get(URL).text
    assert "image_width and image_height are 640x480, not 800x480" in page
    assert "epd7in5_V2 (set by hand)" in page
    assert '<option value="" selected>' in page


def test_hdmi(make_web: MakeWeb) -> None:
    page = make_web(display_type="HDMI").app.test_client().get(URL).text
    assert "<strong>HDMI</strong>" in page
    assert '<option value="" selected>' in page


@pytest.mark.parametrize(
    ("action", "expected"), [("save", []), ("pattern", [Trigger.TEST_PATTERN])]
)
def test_choice(
    client: FlaskClient,
    frame: Frame,
    triggers: list[Request],
    action: str,
    expected: list[Request],
) -> None:
    response = client.post(
        URL, data={"display": INKY, "action": action}, follow_redirects=True
    )
    assert "Saved: Pimoroni Inky wHAT" in response.text
    config = saved(frame)
    assert {name: config.get(name) for name in INKY_SETTINGS} == INKY_SETTINGS
    assert triggers == expected


def test_pattern_of_the_settings_by_hand(
    client: FlaskClient, frame: Frame, triggers: list[Request]
) -> None:
    before = frame.config.path.read_bytes()
    client.post(URL, data={"display": "", "action": "pattern"})
    assert frame.config.path.read_bytes() == before
    assert triggers == [Trigger.TEST_PATTERN]


def test_done(client: FlaskClient, triggers: list[Request]) -> None:
    client.post(URL, data={"action": "done"})
    assert triggers == [Trigger.REDISPLAY]


@pytest.mark.parametrize(
    "data", [{"action": "save", "display": "epd3in7"}, {"action": "other"}]
)
def test_wrong_values(client: FlaskClient, data: dict[str, str]) -> None:
    assert client.post(URL, data=data).status_code == HTTPStatus.BAD_REQUEST


def test_needs_saved_settings(
    client: FlaskClient, frame: Frame, triggers: list[Request]
) -> None:
    frame.config.set("slide_interval", "1234")
    response = client.post(
        URL, data={"display": INKY, "action": "pattern"}, follow_redirects=True
    )
    assert "Save or discard the changed settings first." in response.text
    assert frame.config.get("display") == "epd7in5_V2"
    assert triggers == []


def test_refused_by_the_check(make_web: MakeWeb, triggers: list[Request]) -> None:
    # margins that leave nothing of a smaller display
    web = make_web(safe_margin_left="300", safe_margin_right="200")
    before = web.frame.config.path.read_bytes()
    response = web.app.test_client().post(
        URL, data={"display": INKY, "action": "pattern"}, follow_redirects=True
    )
    assert "Not saved:" in response.text
    assert web.frame.config.path.read_bytes() == before
    assert not web.frame.config.unsaved
    assert triggers == []
