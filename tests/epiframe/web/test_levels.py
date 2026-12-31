"""The levels of the users (viewer, control, admin) in the REST API and the
WebUI, and the audit lines of the changes."""

import io
import logging
from http import HTTPStatus
from unittest.mock import patch

import pytest
from flask import Blueprint
from flask.testing import FlaskClient

from epiframe.core.releases import Release
from epiframe.service.frame import Trigger
from epiframe.users.store import Users
from epiframe.web.app import WebUI
from epiframe.web.extensions import Level, MenuEntry, Website
from tests.epiframe.web.conftest import PASSWORD, MakeWeb, add_with_key


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


@pytest.fixture
def keys(users: Users) -> dict[Level, str]:
    """An API key of a user of each level (named after the level)."""
    return {level: add_with_key(users, level.text, PASSWORD, level) for level in Level}


@pytest.fixture
def secured_client(make_web: MakeWeb) -> FlaskClient:
    return make_web(login=True).app.test_client()


def logged_in(client: FlaskClient, level: Level) -> FlaskClient:
    client.post("/login", data={"username": level.text, "password": PASSWORD})
    return client


def key_status(client: FlaskClient, url: str, key: str) -> int:
    separator = "&" if "?" in url else "?"
    return client.get(f"{url}{separator}api_key={key}").status_code


OK = HTTPStatus.OK
FORBIDDEN = HTTPStatus.FORBIDDEN


# ------------------------------------------------------------------- REST API


@pytest.mark.parametrize(
    ("url", "statuses"),
    [
        ("/api/get_status", (OK, OK, OK)),
        ("/api/get_stats", (OK, OK, OK)),
        ("/api/get_commands", (OK, OK, OK)),
        ("/api/display_power=", (OK, OK, OK)),
        ("/api/display_power=1", (FORBIDDEN, OK, OK)),
        ("/api/action=next", (FORBIDDEN, OK, OK)),
        ("/api/action=longer?argument=2", (FORBIDDEN, OK, OK)),
        ("/api/action=reboot", (FORBIDDEN, FORBIDDEN, None)),  # not run: reboots
        ("/api/get_log", (FORBIDDEN, FORBIDDEN, OK)),
        ("/api/settings", (FORBIDDEN, FORBIDDEN, OK)),
        ("/api/settings/Image", (FORBIDDEN, FORBIDDEN, OK)),
        ("/api/get_support_bundle", (FORBIDDEN, FORBIDDEN, None)),  # slow
    ],
)
def test_api_levels(
    secured_client: FlaskClient,
    keys: dict[Level, str],
    url: str,
    statuses: tuple[int | None, ...],
) -> None:
    for level, status in zip(Level, statuses, strict=True):
        if status is not None:
            assert key_status(secured_client, url, keys[level]) == status, level


def test_forbidden_answer(secured_client: FlaskClient, keys: dict[Level, str]) -> None:
    viewer = keys[Level.VIEWER]

    upload = secured_client.post(
        f"/api/upload_photo?api_key={viewer}",
        data={"file": (io.BytesIO(b"x"), "a.jpg")},
    )
    action = secured_client.get(f"/api/action=next?api_key={viewer}")
    reboot = secured_client.get(f"/api/action=reboot?api_key={keys[Level.CONTROL]}")

    assert upload.status_code == FORBIDDEN
    assert upload.json == {"error": "Forbidden: this needs the control level"}
    assert action.json == {"error": "Forbidden: this needs the control level"}
    assert reboot.json == {"error": "Forbidden: this needs the admin level"}


def test_refused_command_does_not_run(
    make_web: MakeWeb, keys: dict[Level, str], triggers: list[Trigger]
) -> None:
    client = make_web(login=True).app.test_client()

    client.get(f"/api/action=next?api_key={keys[Level.VIEWER]}")
    client.get(f"/api/action=next?api_key={keys[Level.CONTROL]}")

    assert triggers == [Trigger.NEXT_PHOTO]


def test_without_users_everything_is_allowed(client: FlaskClient) -> None:
    assert client.get("/api/get_log").status_code == OK
    assert client.get("/settings/General").status_code == OK


# ---------------------------------------------------------------------- WebUI


@pytest.mark.parametrize(
    ("url", "statuses"),
    [
        ("/", (OK, OK, OK)),
        ("/stats", (OK, OK, OK)),
        ("/api-docs", (OK, OK, OK)),
        ("/_status", (OK, OK, OK)),
        ("/tools", (FORBIDDEN, OK, OK)),
        ("/logs", (FORBIDDEN, FORBIDDEN, OK)),
        ("/_log", (FORBIDDEN, FORBIDDEN, OK)),
        ("/diagnostics", (FORBIDDEN, FORBIDDEN, OK)),
        ("/settings/General", (FORBIDDEN, FORBIDDEN, OK)),
        ("/calibrate-display", (FORBIDDEN, FORBIDDEN, OK)),
        ("/choose-display", (FORBIDDEN, FORBIDDEN, OK)),
        ("/backup", (FORBIDDEN, FORBIDDEN, OK)),
        ("/setup/display", (FORBIDDEN, FORBIDDEN, OK)),
        ("/export", (FORBIDDEN, FORBIDDEN, OK)),
        ("/plugins", (FORBIDDEN, FORBIDDEN, OK)),
        ("/plugins/tiles", (FORBIDDEN, FORBIDDEN, OK)),
        ("/plugins/preview", (FORBIDDEN, FORBIDDEN, OK)),
        ("/drive", (FORBIDDEN, FORBIDDEN, OK)),
    ],
)
def test_page_levels(
    make_web: MakeWeb,
    keys: dict[Level, str],
    url: str,
    statuses: tuple[int, ...],
) -> None:
    web = make_web(login=True)
    for level, status in zip(Level, statuses, strict=True):
        # the same with the session and with the API key of the user
        session = logged_in(web.app.test_client(), level)
        assert session.get(url).status_code == status, (level, "session")
        assert key_status(web.app.test_client(), url, keys[level]) == status, level


def test_forbidden_page(secured_client: FlaskClient, keys: dict[Level, str]) -> None:
    page = logged_in(secured_client, Level.CONTROL).get("/settings/General")

    assert page.status_code == FORBIDDEN
    assert "No access to this page" in page.text
    assert "It needs the <strong>admin</strong> level" in page.text
    assert (
        "<strong>control</strong> has the <strong>control</strong> level" in page.text
    )
    assert '<li class="level level-yours">' in page.text
    assert '<li class="level level-needed">' in page.text
    assert 'id="menu"' in page.text  # in the WebUI frame
    assert "tools-menu" in page.text  # with the user's menu


def test_forbidden_page_with_the_api_key(
    secured_client: FlaskClient, keys: dict[Level, str]
) -> None:
    page = secured_client.get(f"/tools?api_key={keys[Level.VIEWER]}")

    assert page.status_code == FORBIDDEN
    assert "It needs the <strong>control</strong> level" in page.text
    assert "<strong>viewer</strong> has the <strong>viewer</strong> level" in page.text


def test_other_page_errors_stay_plain(client: FlaskClient) -> None:
    page = client.get("/settings/Nothing")

    assert page.status_code == HTTPStatus.NOT_FOUND
    assert "No access" not in page.text


def menu_ids(client: FlaskClient) -> list[str]:
    page = client.get("/").text
    return [
        name
        for name in ("home", "logs", "stats", "settings", "tools", "diagnostics")
        if f"{name}-menu" in page
    ]


def test_menu_follows_the_level(make_web: MakeWeb, keys: dict[Level, str]) -> None:
    web = make_web(login=True)

    viewer = menu_ids(logged_in(web.app.test_client(), Level.VIEWER))
    control = menu_ids(logged_in(web.app.test_client(), Level.CONTROL))
    admin = menu_ids(logged_in(web.app.test_client(), Level.ADMIN))

    assert viewer == ["home", "stats"]
    assert control == ["home", "stats", "tools"]
    assert admin == ["home", "logs", "stats", "settings", "tools", "diagnostics"]


def test_home_page_controls(make_web: MakeWeb, keys: dict[Level, str]) -> None:
    web = make_web(login=True)

    viewer = logged_in(web.app.test_client(), Level.VIEWER).get("/").text
    control = logged_in(web.app.test_client(), Level.CONTROL).get("/").text

    assert "upload_photo" not in viewer
    assert 'id="next"' not in viewer
    assert "_upload_photo" in control
    assert 'id="next"' in control
    upload = logged_in(web.app.test_client(), Level.VIEWER).post("/_upload_photo")
    assert upload.status_code == FORBIDDEN


def test_tools_of_a_control_user(make_web: MakeWeb, keys: dict[Level, str]) -> None:
    web = make_web(login=True)
    release = patch("epiframe.web.pages.new_version", return_value=None)

    with release:
        control = logged_in(web.app.test_client(), Level.CONTROL).get("/tools").text
        admin = logged_in(web.app.test_client(), Level.ADMIN).get("/tools").text

    assert 'id="next"' in control
    assert 'id="longer"' in control
    assert 'id="restart"' not in control
    assert "poweroff" not in control
    assert 'id="restart"' in admin
    assert "poweroff" in admin


def test_update_steps_only_for_admins(
    make_web: MakeWeb, keys: dict[Level, str]
) -> None:
    web = make_web(login=True)
    release = Release("v9.9.9", "https://example.org", "notes")

    with patch("epiframe.web.pages.new_version", return_value=release):
        control = logged_in(web.app.test_client(), Level.CONTROL).get("/tools").text
        admin = logged_in(web.app.test_client(), Level.ADMIN).get("/tools").text

    assert "v9.9.9" not in control
    assert "v9.9.9" in admin


# --------------------------------------------------------------- plugin pages


def test_plugin_website_is_for_admins(
    make_web: MakeWeb, keys: dict[Level, str]
) -> None:
    web = make_web(plugins=True, login=True)

    assert key_status(web.app.test_client(), "/plugin1", keys[Level.CONTROL]) == 403
    assert key_status(web.app.test_client(), "/plugin1", keys[Level.ADMIN]) == OK
    viewer = logged_in(web.app.test_client(), Level.VIEWER).get("/").text
    assert "server-menu" not in viewer


def test_plugin_website_with_a_level(make_web: MakeWeb, keys: dict[Level, str]) -> None:
    page = Blueprint("viewer_page", __name__)
    page.add_url_rule("/viewer_page", view_func=lambda: "for everybody")
    entries = [
        MenuEntry("Open", "/viewer_page", "open-menu", "bi bi-eye"),
        MenuEntry("Admin", "/viewer_page", "admin-menu", "bi bi-eye", Level.ADMIN),
    ]

    def add_website(*arguments: object) -> list[Website]:
        return [Website(page, entries, Level.VIEWER)]

    with patch("tests.plugins.plugin1._plugin.Plugin.add_website", add_website):
        web: WebUI = make_web(plugins=True, login=True)

    viewer = logged_in(web.app.test_client(), Level.VIEWER)
    assert viewer.get("/viewer_page").text == "for everybody"
    home = viewer.get("/").text
    assert "open-menu" in home
    assert "admin-menu" not in home  # the entry's own level counts too


# ---------------------------------------------------------------------- audit


def test_audit_of_api_commands(
    secured_client: FlaskClient,
    keys: dict[Level, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    secured_client.get(f"/api/action=longer?argument=2&api_key={keys[Level.CONTROL]}")
    secured_client.get(f"/api/display_power=0?api_key={keys[Level.CONTROL]}")
    secured_client.get(f"/api/action=next?api_key={keys[Level.VIEWER]}")  # refused
    secured_client.get(f"/api/get_status?api_key={keys[Level.CONTROL]}")  # a read

    assert caplog.messages == [
        "API key of 'control' (127.0.0.1): command longer 2",
        "API key of 'control' (127.0.0.1): display power 0",
    ]


def test_audit_of_the_webui(
    make_web: MakeWeb,
    keys: dict[Level, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = make_web(login=True).app.test_client()
    client.post("/login", data={"username": "admin", "password": "wrong"})
    logged_in(client, Level.ADMIN)
    client.get("/api/action=next")
    client.post("/settings/General", data={"action": "save"})
    client.post("/settings/General", data={"action": "cancel"})  # not saved
    client.post("/_upload_photo", data={"file": (io.BytesIO(b"x"), "beach.jpg")})
    client.get("/logout")

    user = "WebUI user 'admin' (127.0.0.1)"
    assert [message for message in caplog.messages if "127.0.0.1" in message] == [
        "WebUI (127.0.0.1): failed login as 'admin'",
        f"{user}: logged in (admin)",
        f"{user}: command next",
        f"{user}: settings of General saved",
        f"{user}: photo 'beach.jpg' uploaded",
        f"{user}: logged out",
    ]
    assert caplog.records[0].levelno == logging.WARNING


def test_audit_without_users(
    client: FlaskClient, caplog: pytest.LogCaptureFixture
) -> None:
    client.get("/api/action=next")

    assert caplog.messages[-1] == "Without login (127.0.0.1): command next"


def test_audit_of_admin_pages(
    make_web: MakeWeb, caplog: pytest.LogCaptureFixture
) -> None:
    web = make_web(plugins=True)
    client = web.app.test_client()
    exported = client.get("/export").data
    plugins = web.frame.plugins
    order = plugins.read_order()  # tests/plugins: restored below

    try:
        client.post("/calibrate-display", data={"action": "done"})
        client.post("/plugins/order", data={"move": "0:down"})
        client.post("/plugins/order", data={"action": "defaults"})
        client.post("/import", data={"file": (io.BytesIO(exported), "config.cfg")})
    finally:
        plugins.save_order(order)

    who = "Without login (127.0.0.1)"
    assert [m for m in caplog.messages if m.startswith(who)] == [
        f"{who}: display calibration done",
        f"{who}: plugin order changed",
        f"{who}: plugin order reset",
        f"{who}: settings imported",
    ]
