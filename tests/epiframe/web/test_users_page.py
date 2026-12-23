import logging
import re
from http import HTTPStatus

import pytest
from flask.testing import FlaskClient

from epiframe.users.store import Users
from epiframe.web.app import WebUI
from epiframe.web.extensions import Level
from tests.epiframe.web.conftest import PASSWORD, MakeWeb

NEW = {"password": "new", "repeated": "new"}
TYPO = {"password": "new", "repeated": "other"}


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


@pytest.fixture
def web(make_web: MakeWeb) -> WebUI:
    web = make_web()
    web.login_from_users = True
    return web


def logged_in(web: WebUI, users: Users, level: Level = Level.ADMIN) -> FlaskClient:
    """The client of a new user named like the level."""
    users.add(level.text, PASSWORD, level)
    client = web.app.test_client()
    client.post("/login", data={"username": level.text, "password": PASSWORD})
    return client


def send(client: FlaskClient, action: str, **form: str) -> str:
    """The page after the action."""
    response = client.post(
        "/users", data={"action": action, **form}, follow_redirects=True
    )
    assert response.status_code == HTTPStatus.OK
    return response.text


def shown_key(page: str) -> str:
    found = re.search(r'id="new-key" value="(\w+)"', page)
    assert found
    return found[1]


def level_of(users: Users, name: str) -> Level | None:
    user = users.by_username(name)
    return user.level if user else None


# ------------------------------------------------------------------- first user


def test_without_users(web: WebUI, users: Users) -> None:
    client = web.app.test_client()
    page = client.get("/users").text
    assert "No users: anyone in your network" in page
    assert "Add the first user" in page
    assert 'id="account"' not in page
    assert 'title="Users"' in page

    # the level can't be chosen: an admin, logged in at once
    page = send(client, "add", username="ann", level="viewer", **NEW)

    assert "asks for this login from now on" in page
    assert "Logged in as <strong>ann</strong>" in page
    assert level_of(users, "ann") is Level.ADMIN
    assert "/login" in web.app.test_client().get("/users").location


def test_first_user_refused(web: WebUI, users: Users) -> None:
    page = send(web.app.test_client(), "add", username="ann", **TYPO)
    assert "Not added: Type the same new password twice." in page
    assert not users.login_needed()


# --------------------------------------------------------------------- an admin


def test_add(web: WebUI, users: Users, caplog: pytest.LogCaptureFixture) -> None:
    client = logged_in(web, users)

    page = send(client, "add", username=" <b> ", level="viewer", **NEW)

    assert "&lt;b&gt; is added." in page
    assert users.authenticate("<b>", "new").level is Level.VIEWER
    assert "user '<b>' added (viewer)" in caplog.text
    assert "already exists" in send(
        client, "add", username="<b>", level="viewer", **NEW
    )
    assert "Wrong level" in send(client, "add", username="x", level="boss", **NEW)
    assert level_of(users, "x") is None


def test_level(web: WebUI, users: Users) -> None:
    client = logged_in(web, users)
    users.add("bob", PASSWORD, Level.VIEWER)

    assert "bob is control now" in send(
        client, "level", username="bob", level="control"
    )
    assert level_of(users, "bob") is Level.CONTROL
    # somebody must stay an admin
    for action in ("level", "delete"):
        page = send(client, action, username="admin", level="viewer")
        assert "the frame needs an admin" in page
    assert level_of(users, "admin") is Level.ADMIN
    send(client, "level", username="bob", level="admin")
    client.post(
        "/users", data={"action": "level", "username": "admin", "level": "viewer"}
    )
    assert level_of(users, "admin") is Level.VIEWER


def test_delete(web: WebUI, users: Users) -> None:
    client = logged_in(web, users)
    users.add("bob", PASSWORD)

    assert "Delete bob with the API key?" in client.get("/users").text
    assert "bob is deleted." in send(client, "delete", username="bob")
    assert "doesn&#39;t exist" in send(client, "delete", username="bob")
    # the last one: open again
    assert "Delete the last user?" in client.get("/users").text
    assert "No users: anyone" in send(client, "delete", username="admin")


def test_set_password(web: WebUI, users: Users) -> None:
    client = logged_in(web, users)
    users.add("bob", PASSWORD)

    page = send(client, "reset", username="bob", **TYPO)
    assert "same new password twice" in page
    page = send(client, "reset", username="bob", **NEW)

    assert "The password of bob is changed." in page
    assert users.authenticate("bob", "new")


def test_keys(web: WebUI, users: Users, caplog: pytest.LogCaptureFixture) -> None:
    client = logged_in(web, users)
    users.add("bob", PASSWORD, Level.VIEWER)
    assert "Revoke" not in client.get("/users").text

    answer = client.post("/users", data={"action": "key", "username": "bob"})

    assert answer.headers["Cache-Control"] == "no-store"
    assert "The new API key of bob" in answer.text
    assert "not used yet" in answer.text
    key = shown_key(answer.text)
    assert key not in caplog.text
    assert key not in client.get("/users").text  # shown once
    script = web.app.test_client()
    status = script.get(f"/api/get_status?api_key={key}")
    assert status.status_code == HTTPStatus.OK
    assert re.search(r"used \d{4}-\d\d-\d\d, about", client.get("/users").text)
    page = send(client, "revoke", username="bob")
    assert "The API key of bob doesn&#39;t work any more." in page
    status = script.get(f"/api/get_status?api_key={key}")
    assert status.status_code == HTTPStatus.UNAUTHORIZED


# ------------------------------------------------------------------ own account


def test_own_account(web: WebUI, users: Users) -> None:
    client = logged_in(web, users, Level.VIEWER)
    users.add("ann", PASSWORD)

    page = client.get("/users").text

    assert 'title="Account"' in page
    assert "Logged in as <strong>viewer</strong>" in page
    assert "ann" not in page
    assert 'id="add-user"' not in page
    page = send(client, "key", username="viewer")
    assert "not used yet" in page
    assert users.by_api_key(shown_key(page))
    send(client, "revoke", username="viewer")
    assert not users.authenticate("viewer", PASSWORD).has_key


def test_own_password(web: WebUI, users: Users) -> None:
    client = logged_in(web, users, Level.CONTROL)

    page = send(client, "password", username="control", current="x", **NEW)
    assert "Wrong password!" in page
    page = send(client, "password", username="control", current=PASSWORD, **NEW)

    assert "Your password is changed." in page
    assert users.authenticate("control", "new")


@pytest.mark.parametrize(
    ("action", "name"),
    [
        ("add", "x"),
        ("key", "ann"),
        ("revoke", "ann"),
        ("password", "ann"),
        ("reset", "ann"),
        ("delete", "ann"),
        ("level", "control"),
        ("delete", "control"),
        ("reset", "control"),
    ],
)
def test_others_need_an_admin(web: WebUI, users: Users, action: str, name: str) -> None:
    client = logged_in(web, users, Level.CONTROL)
    users.add("ann", PASSWORD)
    old = users.new_key("ann")
    form = {"action": action, "username": name, "level": "admin", **NEW}

    answer = client.post("/users", data=form | {"current": PASSWORD})

    assert answer.status_code == HTTPStatus.FORBIDDEN
    assert [user.username for user in users.all()] == ["control", "ann"]
    assert level_of(users, "control") is Level.CONTROL
    assert users.by_api_key(old)
    assert users.authenticate("ann", PASSWORD)
    assert users.authenticate("control", PASSWORD)


def test_unknown_action(web: WebUI, users: Users) -> None:
    client = logged_in(web, users)
    users.add("bob", PASSWORD)
    # the password of somebody else: "reset"
    for action in ("x", "password"):
        answer = client.post("/users", data={"action": action, "username": "bob"})
        assert answer.status_code == HTTPStatus.BAD_REQUEST


def test_form_of_another_site(web: WebUI, users: Users) -> None:
    web.app.config["WTF_CSRF_ENABLED"] = True
    answer = web.app.test_client().post(
        "/users", data={"action": "add", "username": "x", **NEW}
    )
    assert answer.status_code == HTTPStatus.BAD_REQUEST
    assert not users.login_needed()
