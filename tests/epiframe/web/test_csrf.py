import re
from http import HTTPStatus
from io import BytesIO
from typing import Any

import pytest
from flask.testing import FlaskClient

from epiframe.service.frame import Trigger
from epiframe.users.store import Users
from epiframe.web.app import WebUI
from epiframe.web.csrf import CROSS_SITE, SESSION_REFUSED
from tests.epiframe.web.conftest import PASSWORD, MakeWeb, add_with_key

NEXT = "/api/action=next"


def site(value: str) -> dict[str, str]:
    return {"Sec-Fetch-Site": value}


def meta_token(page: str) -> str:
    found = re.search(r'<meta name="csrf-token" content="([^"]+)"', page)
    assert found is not None
    return found.group(1)


def form_token(page: str) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', page)
    assert found is not None
    return found.group(1)


# ------------------------------------------------------------- cross-site


@pytest.mark.parametrize("value", ["cross-site", "same-site", "Cross-Site"])
def test_cross_site_change_is_refused(
    client: FlaskClient, triggers: list[Trigger], value: str
) -> None:
    response = client.get(NEXT, headers=site(value))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json == {"error": CROSS_SITE}
    assert triggers == []


@pytest.mark.parametrize("value", ["same-origin", "none"])
def test_own_site_change_runs(
    client: FlaskClient, triggers: list[Trigger], value: str
) -> None:
    assert client.get(NEXT, headers=site(value)).status_code == HTTPStatus.OK
    assert triggers == [Trigger.NEXT_PHOTO]


def test_display_power_is_a_change(client: FlaskClient) -> None:
    response = client.get("/api/display_power=0", headers=site("cross-site"))

    assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.parametrize(
    ("origin", "status"),
    [
        ("http://evil.example", HTTPStatus.FORBIDDEN),
        ("null", HTTPStatus.FORBIDDEN),
        ("http://localhost", HTTPStatus.OK),  # the test client's host
    ],
)
def test_origin_of_browsers_without_fetch_metadata(
    client: FlaskClient, origin: str, status: HTTPStatus
) -> None:
    assert client.get(NEXT, headers={"Origin": origin}).status_code == status


def test_api_clients_without_browser_headers(client: FlaskClient) -> None:
    assert client.get(NEXT).status_code == HTTPStatus.OK


def test_cross_site_reads_are_allowed(client: FlaskClient) -> None:
    # e.g. a dashboard of another site showing the photo or the status
    for path in ("/api/get_status", "/", "/static/css/epiframe.css"):
        assert client.get(path, headers=site("cross-site")).status_code == HTTPStatus.OK


def test_cross_site_page_post_is_refused(client: FlaskClient) -> None:
    form = {"slide_interval": "1200", "action": "save"}

    response = client.post("/settings/Display", data=form, headers=site("cross-site"))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert CROSS_SITE in response.text  # the error page


def test_valid_api_key_is_never_cross_site(
    secured: WebUI, user_key: str, triggers: list[Trigger]
) -> None:
    client = secured.app.test_client()

    response = client.get(f"{NEXT}?api_key={user_key}", headers=site("cross-site"))

    assert response.status_code == HTTPStatus.OK
    assert triggers == [Trigger.NEXT_PHOTO]


def test_wrong_api_key_doesnt_skip_the_check(
    client: FlaskClient, triggers: list[Trigger]
) -> None:
    response = client.get(f"{NEXT}?api_key=guess", headers=site("cross-site"))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert triggers == []


# ------------------------------------------------- the token of the session


@pytest.fixture
def checked(make_web: MakeWeb, users: Users) -> FlaskClient:
    """Logged in by the session, with the CSRF checks on."""
    web = make_web(login=True)
    web.app.config["WTF_CSRF_ENABLED"] = True
    users.add("user", PASSWORD)
    client = web.app.test_client()
    token = form_token(client.get("/login").text)
    data = {"username": "user", "password": PASSWORD, "csrf_token": token}
    assert client.post("/login", data=data).location == "/"
    return client


def test_session_api_change_needs_the_token(
    checked: FlaskClient, triggers: list[Trigger]
) -> None:
    response = checked.get(NEXT)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json == {"error": SESSION_REFUSED}
    assert triggers == []


def test_session_api_change_with_the_token(
    checked: FlaskClient, triggers: list[Trigger]
) -> None:
    token = meta_token(checked.get("/").text)

    response = checked.get(NEXT, headers={"X-CSRFToken": token})

    assert response.status_code == HTTPStatus.OK
    assert triggers == [Trigger.NEXT_PHOTO]


def test_session_api_reads_need_no_token(checked: FlaskClient) -> None:
    assert checked.get("/api/get_status").status_code == HTTPStatus.OK


def test_api_key_needs_no_token(
    make_web: MakeWeb, users: Users, triggers: list[Trigger]
) -> None:
    web = make_web(login=True)
    web.app.config["WTF_CSRF_ENABLED"] = True
    key = add_with_key(users, "user", PASSWORD)
    client = web.app.test_client()

    assert client.get(f"{NEXT}?api_key={key}").status_code == HTTPStatus.OK
    assert triggers == [Trigger.NEXT_PHOTO]


def test_pages_send_the_token_with_htmx(checked: FlaskClient) -> None:
    page = checked.get("/").text
    token = meta_token(page)

    assert f"""hx-headers='{{"X-CSRFToken": "{token}"}}'""" in page


def test_login_needs_the_token(make_web: MakeWeb, users: Users) -> None:
    web = make_web(login=True)
    web.app.config["WTF_CSRF_ENABLED"] = True
    users.add("user", PASSWORD)
    client = web.app.test_client()

    response = client.post("/login", data={"username": "user", "password": PASSWORD})

    assert response.location == "/login"
    assert "The page has expired, please log in again." in client.get("/login").text
    assert client.get("/api/get_status").status_code == HTTPStatus.UNAUTHORIZED


def test_upload_needs_the_token(make_web: MakeWeb) -> None:
    web = make_web()
    web.app.config["WTF_CSRF_ENABLED"] = True
    client = web.app.test_client()
    data: dict[str, Any] = {"file": (BytesIO(b"x"), "photo.jpg")}

    response = client.post("/_upload_photo", data=data)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    page = client.get("/").text
    data = {"file": (BytesIO(b"x"), "photo.jpg"), "csrf_token": form_token(page)}
    assert client.post("/_upload_photo", data=data).status_code == HTTPStatus.FOUND
