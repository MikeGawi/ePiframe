import logging
from http import HTTPStatus
from typing import Any

import pytest
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from epiframe.config.changes import UNSAVED
from epiframe.config.secrets import HIDDEN
from epiframe.service.frame import Frame
from epiframe.users.store import Users
from epiframe.web.app import WebUI
from epiframe.web.extensions import Level
from tests.epiframe.web.conftest import PASSWORD, Checker, add_with_key

URL = "/api/settings"
TOKEN = "123:secret"  # noqa: S105 (test token)


def patch_settings(client: FlaskClient, values: Any, **options: Any) -> TestResponse:
    return client.patch(URL, json=values, **options)


def by_name(section: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {setting["name"]: setting for setting in section["settings"]}


def test_get_settings(client: FlaskClient, frame: Frame, check: Checker) -> None:
    sections = check(client.get(URL), URL)["sections"]

    assert [section["name"] for section in sections] == frame.config.get_sections()
    names = [name for section in sections for name in by_name(section)]
    assert sorted(names) == sorted(prop.name for prop in frame.config.settings)


@pytest.mark.parametrize("name", ["Display", "display"])
def test_get_section(client: FlaskClient, check: Checker, name: str) -> None:
    section = check(client.get(f"{URL}/{name}"), f"{URL}/<section>")

    assert section["name"] == "Display"
    interval = by_name(section)["slide_interval"]
    description = interval.pop("description")
    assert "photo" in description
    assert interval == {
        "name": "slide_interval",
        "value": interval["default"],
        "default": interval["default"],
        "type": "INTEGER",
        "choices": [],
        "minimum": 180,
        "maximum": None,
        "active": True,
        "restart": False,
    }


def test_get_section_with_a_space(client: FlaskClient) -> None:
    section = client.get(f"{URL}/Web%20interface").json or {}

    assert by_name(section)["web_port"]["restart"]
    assert by_name(section)["show_stats"]["choices"] == ["0", "1"]


def test_unknown_section(client: FlaskClient, check: Checker) -> None:
    response = client.get(f"{URL}/What")

    assert response.status_code == HTTPStatus.NOT_FOUND
    answer = check(response, f"{URL}/<section>")
    assert answer == {"error": "Unknown section 'What'!"}


def test_secrets_are_hidden(client: FlaskClient, frame: Frame) -> None:
    frame.config.set("token", TOKEN)
    frame.config.save()

    response = client.get(f"{URL}/Telegram bot")

    assert by_name(response.json or {})["token"]["value"] == HIDDEN
    assert TOKEN not in response.text


def test_change(
    client: FlaskClient,
    frame: Frame,
    check: Checker,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")

    response = patch_settings(client, {"slide_interval": 1800, "web_port": "8080"})

    assert check(response, URL, "patch") == {
        "changed": ["slide_interval", "web_port"],
        "restart": ["web_port"],
        "warnings": {},
    }
    assert frame.slide_interval == 1800  # used at once
    assert "slide_interval=1800\n" in frame.config_file.read_text()
    assert "settings changed: slide_interval=1800, web_port=8080" in caplog.text


def test_body_without_the_json_type(client: FlaskClient, frame: Frame) -> None:
    """``curl -d`` without the header."""
    response = client.patch(URL, data='{"contrast": 0}')

    assert response.status_code == HTTPStatus.OK
    assert frame.config.get("contrast") == "0"


def test_same_values(
    client: FlaskClient, frame: Frame, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")
    before = frame.config_file.stat().st_mtime_ns

    response = patch_settings(client, {"slide_interval": frame.slide_interval})

    assert (response.json or {})["changed"] == []
    assert frame.config_file.stat().st_mtime_ns == before
    assert "settings changed" not in caplog.text


def test_wrong_values(client: FlaskClient, frame: Frame, check: Checker) -> None:
    before = frame.config_file.read_text()

    response = patch_settings(client, {"slide_interval": 5, "contrast": 0, "x": 1})

    assert response.status_code == HTTPStatus.BAD_REQUEST
    answer = check(response, URL, "patch")
    assert answer["errors"] == {"x": "Unknown setting 'x'!"}
    response = patch_settings(client, {"slide_interval": 5, "contrast": 0})
    message = "slide_interval configuration entry should be >= 180!"
    assert response.json == {"error": message, "errors": {"slide_interval": message}}
    assert frame.config_file.read_text() == before
    assert not frame.config.unsaved


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("[1]", "The request body must be a JSON object"),
        ("{", "The request body must be a JSON object"),
        ("", "The request body must be a JSON object"),
        (
            '{"contrast": null}',
            "Wrong type of 'contrast', expected one of: str, int, float, bool",
        ),
        (
            '{"contrast": [1]}',
            "Wrong type of 'contrast', expected one of: str, int, float, bool",
        ),
    ],
)
def test_wrong_body(client: FlaskClient, body: str, message: str) -> None:
    response = client.patch(URL, data=body)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json == {"error": message}


def test_unsaved_changes_of_the_webui(
    client: FlaskClient, frame: Frame, check: Checker
) -> None:
    client.post("/settings/Image", data={"contrast": "33"})
    assert frame.config.unsaved

    response = patch_settings(client, {"brightness": 5})

    assert response.status_code == HTTPStatus.CONFLICT
    assert check(response, URL, "patch") == {"error": UNSAVED}
    assert frame.config.get("contrast") == "33"  # still there
    # the saved value is answered
    section = client.get(f"{URL}/Image").json or {}
    assert by_name(section)["contrast"]["value"] == "10"


# ------------------------------------------------------------------------- access


def test_change_needs_an_admin(secured: WebUI, users: Users) -> None:
    client = secured.app.test_client()

    key = add_with_key(users, "tablet", PASSWORD, Level.CONTROL)

    refused = patch_settings(client, {"contrast": 0}, query_string={"api_key": key})

    assert refused.status_code == HTTPStatus.FORBIDDEN
    assert patch_settings(client, {}).status_code == HTTPStatus.UNAUTHORIZED
    assert secured.frame.config.get("contrast") == "10"


def test_cross_site_change_is_refused(client: FlaskClient, frame: Frame) -> None:
    headers = {"Sec-Fetch-Site": "cross-site"}

    response = patch_settings(client, {"contrast": 0}, headers=headers)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert frame.config.get("contrast") == "10"
