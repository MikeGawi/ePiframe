from http import HTTPStatus
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.core.first_setup import FirstSetup
from epiframe.service.frame import Frame, Request, Trigger
from epiframe.users.store import Users
from epiframe.web.extensions import Level
from tests.epiframe.web.conftest import PASSWORD, MakeWeb, add_with_key

LOGIN = {"username": "ann", "password": PASSWORD, "repeated": PASSWORD}


@pytest.fixture(autouse=True)
def pending(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FirstSetup:
    """A new frame."""
    monkeypatch.setattr(paths, "SETUP_FILE", str(tmp_path / "setup.pending"))
    setup = FirstSetup()
    setup.path.touch()
    return setup


def send(client: FlaskClient, step: str, action: str, **form: str) -> str:
    """The address the step leads to."""
    response = client.post(f"/setup/{step}", data={"action": action, **form})
    assert response.status_code == HTTPStatus.FOUND
    return response.location


def saved(frame: Frame) -> ConfigManager:
    return ConfigManager(frame.config.path, paths.CONFIG_FILE_DEFAULT)


def test_home_leads_to_the_setup(client: FlaskClient, pending: FirstSetup) -> None:
    assert client.get("/").location == "/setup"
    assert client.get("/setup").location == "/setup/user"
    assert 'id="setup-pending"' in client.get("/stats").text
    assert 'id="setup-pending"' not in client.get("/setup/user").text
    assert send(client, "display", "leave") == "/"
    assert not pending.pending
    assert client.get("/").status_code == HTTPStatus.OK
    assert 'id="setup-pending"' not in client.get("/stats").text


def test_only_for_admins(make_web: MakeWeb, users: Users) -> None:
    web = make_web(login=True)
    key = add_with_key(users, "viewer", PASSWORD, Level.VIEWER)
    client = web.app.test_client()
    page = client.get("/", headers={"Authorization": key})
    assert page.status_code == HTTPStatus.OK
    assert 'id="setup-pending"' not in page.text


def test_goes_on_with_the_last_step(client: FlaskClient, pending: FirstSetup) -> None:
    assert send(client, "user", "next") == "/setup/display"
    assert pending.step == "display"
    assert client.get("/setup").location == "/setup/display"
    assert send(client, "photo", "next") == "/setup/photo"


def test_again_from_the_settings(client: FlaskClient, pending: FirstSetup) -> None:
    pending.finish()
    assert 'id="setup"' in client.get("/settings/General").text
    assert client.get("/setup").location == "/setup/user"
    assert "Skip the setup" not in client.get("/setup/user").text
    assert send(client, "user", "next") == "/setup/display"
    assert not pending.pending


def test_unknown(client: FlaskClient) -> None:
    assert client.get("/setup/x").status_code == HTTPStatus.NOT_FOUND
    answer = client.post("/setup/photo", data={"action": "add"})
    assert answer.status_code == HTTPStatus.BAD_REQUEST


# ------------------------------------------------------------------------ login


def test_login(make_web: MakeWeb, users: Users) -> None:
    web = make_web()
    web.login_from_users = True
    client = web.app.test_client()
    page = client.get("/setup/user").text
    assert "Without a login anyone" in page
    assert 'id="setup-restore"' in page
    assert send(client, "user", "add", **LOGIN) == "/setup/display"
    assert users.authenticate("ann", PASSWORD).level is Level.ADMIN
    # logged in already; others are asked for the login
    page = client.get("/setup/display").text
    assert "asks for this login" in page
    assert "1. Display" in page
    assert client.get("/setup/user").location == "/setup"
    other = web.app.test_client()
    assert "/login" in other.get("/setup/display").location


@pytest.mark.parametrize(
    ("form", "message"),
    [
        (LOGIN | {"repeated": "x"}, "Type the same new password twice"),
        (LOGIN | {"password": "", "repeated": ""}, "Type the same new password twice"),
        (LOGIN | {"username": " "}, "Username can&#39;t be empty"),
    ],
)
def test_wrong_login(
    client: FlaskClient, users: Users, form: dict[str, str], message: str
) -> None:
    assert send(client, "user", "add", **form) == "/setup/user"
    assert message in client.get("/setup/user").text
    assert not users.login_needed()


def test_only_the_first_user(client: FlaskClient, users: Users) -> None:
    users.add("bob", PASSWORD)
    assert send(client, "user", "add", **LOGIN) == "/setup/display"
    assert users.by_username("ann") is None


# ---------------------------------------------------------------------- display


def test_display(client: FlaskClient, frame: Frame, triggers: list[Request]) -> None:
    page = client.get("/setup/display").text
    assert 'value="epd7in5_V2/800x480/BW" selected' in page
    assert '<option value="horizontal" selected>' in page
    choice = {"display": "what/400x300/BW+Red", "orientation": "left"}
    assert send(client, "display", "pattern", **choice) == "/setup/display"
    assert triggers == [Trigger.TEST_PATTERN]
    config = saved(frame)
    names = ("display", "horizontal", "rotation")
    assert [config.get(name) for name in names] == ["what", "0", "270"]
    assert '<option value="left" selected>' in client.get("/setup/display").text
    assert send(client, "display", "save", **choice) == "/setup/source"


def test_display_not_saved(
    client: FlaskClient, frame: Frame, triggers: list[Request]
) -> None:
    frame.config.set("slide_interval", "999")
    for action in ("pattern", "save"):
        assert send(client, "display", action, display="") == "/setup/display"
    assert triggers == []


def test_orientation_set_by_hand(make_web: MakeWeb) -> None:
    client = make_web(horizontal="0", rotation="90", turned="1").app.test_client()
    assert '<option value="right" selected>' in client.get("/setup/display").text


def test_orientation_unknown(client: FlaskClient, frame: Frame) -> None:
    frame.config.set("horizontal", "x")
    page = client.get("/setup/display").text
    assert page.count(" selected") == 1  # only the display


# ---------------------------------------------------------------------- photos


def test_source(client: FlaskClient, frame: Frame, tmp_path: Path) -> None:
    page = client.get("/setup/source").text
    assert 'id="use_local" checked' in page
    assert "none with photos" in page
    folder = tmp_path / "new" / "photos"
    form = {"use_local": "on", "local_path": str(folder)}
    assert send(client, "source", "save", **form) == "/setup/photo"
    assert folder.is_dir()
    assert saved(frame).get("local_path") == str(folder)
    assert send(client, "source", "save", **form) == "/setup/photo"  # no change
    assert send(client, "source", "save") == "/setup/photo"
    assert saved(frame).getint("use_local") == 0


def test_source_not_saved(client: FlaskClient, frame: Frame, tmp_path: Path) -> None:
    (tmp_path / "file").touch()
    form = {"use_local": "on", "local_path": str(tmp_path / "file" / "x")}
    assert send(client, "source", "save", **form) == "/setup/source"
    assert "can&#39;t be created" in client.get("/setup/source").text
    form["local_path"] = f"{tmp_path}/a\nb"
    assert send(client, "source", "save", **form) == "/setup/source"
    assert "Not saved" in client.get("/setup/source").text
    frame.config.set("slide_interval", "999")
    assert send(client, "source", "save") == "/setup/source"


def test_photo(client: FlaskClient, triggers: list[Request]) -> None:
    assert "No photos found yet" in client.get("/setup/photo").text
    assert send(client, "photo", "show") == "/setup/photo"
    assert triggers == [Trigger.NEXT_PHOTO]


def test_photos_found(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epiframe.web.setup_page.photo_count", lambda _: 12)
    page = client.get("/setup/photo").text
    assert '<strong id="setup-photos">12</strong>' in page
    assert "No photos found yet" not in page
