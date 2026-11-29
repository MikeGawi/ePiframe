import os
from http import HTTPStatus

from flask.testing import FlaskClient

from epiframe.service.frame import Frame
from epiframe.version import VERSION
from epiframe.web.app import WebUI
from tests.epiframe.web.conftest import MakeWeb

HTMX = {"HX-Request": "true"}


def thumbs(frame: Frame) -> tuple[float, float]:
    """Write both thumbnails; their modification times."""
    times = []
    for name, mtime in (
        ("thumb_photo_download_name", 1000.0),
        ("thumb_photo_convert_filename", 2000.0),
    ):
        path = frame.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
        os.utime(path, (mtime, mtime))
        times.append(mtime)
    return times[0], times[1]


# -------------------------------------------------------------------- status


def test_status(client: FlaskClient) -> None:
    response = client.get("/_status", headers=HTMX)

    assert response.status_code == HTTPStatus.OK
    assert "<dt>State:</dt> <dd>Idle</dd>" in response.text
    assert "Next update:" in response.text
    assert "<html" not in response.text


# -------------------------------------------------------------------- photos


def test_no_photos(client: FlaskClient) -> None:
    page = client.get("/_photos").text

    assert page.count("No photo!") == 2
    assert "original=0&amp;converted=0" in page  # the next poll


def test_photos(client: FlaskClient, frame: Frame) -> None:
    thumbs(frame)

    page = client.get("/_photos").text

    assert "/api/get_image?original=1&amp;thumb=1&amp;t=1000.0" in page
    assert "/api/get_image?original=0&amp;thumb=1&amp;t=2000.0" in page
    assert "original=1000.0&amp;converted=2000.0" in page


def test_photos_not_changed(client: FlaskClient, frame: Frame) -> None:
    original, converted = thumbs(frame)

    response = client.get(f"/_photos?original={original}&converted={converted}")

    assert response.status_code == HTTPStatus.NO_CONTENT


def test_photos_changed(client: FlaskClient, frame: Frame) -> None:
    thumbs(frame)

    response = client.get("/_photos?original=1000&converted=0")

    assert response.status_code == HTTPStatus.OK
    assert "t=2000.0" in response.text


def test_photos_with_wrong_versions(client: FlaskClient) -> None:
    response = client.get("/_photos?original=x&converted=0")

    assert response.status_code == HTTPStatus.OK


# ---------------------------------------------------------------------- login


def test_fragment_without_login_for_htmx(secured: WebUI) -> None:
    headers = HTMX | {"HX-Current-URL": "http://frame/tools"}

    response = secured.app.test_client().get("/_status", headers=headers)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.headers["HX-Redirect"].startswith("/login?next=")
    assert "tools" in response.headers["HX-Redirect"]


def test_fragment_without_login(secured: WebUI) -> None:
    response = secured.app.test_client().get("/_photos")

    assert response.status_code == HTTPStatus.FOUND
    assert response.location.startswith("/login")


# ----------------------------------------------------------------- page frame


def test_active_menu_entry(client: FlaskClient) -> None:
    page = client.get("/tools").text

    assert 'class="nav-link tools-menu active" aria-current="page"' in page
    assert 'class="nav-link home-menu link-body-emphasis"' in page


def test_active_menu_entry_of_a_subpage(client: FlaskClient) -> None:
    page = client.get("/settings/Sources").text

    assert 'class="nav-link settings-menu active"' in page


def test_theme(make_web: MakeWeb) -> None:
    dark = make_web(dark_theme="1").app.test_client().get("/").text
    light = make_web(dark_theme="0").app.test_client().get("/").text

    assert 'data-bs-theme="dark"' in dark
    assert 'data-bs-theme="light"' in light


def test_version_in_the_menu(client: FlaskClient) -> None:
    assert VERSION in client.get("/logs").text  # the page does not pass it


def test_messages(client: FlaskClient) -> None:
    client.post("/_upload_photo", data={})

    page = client.get("/").text

    assert "alert-danger" in page
    assert "No file!" in page


def test_new_pages_without_jquery(client: FlaskClient) -> None:
    page = client.get("/").text

    assert "htmx.min.js" in page
    assert "jquery" not in page


def test_old_pages_with_jquery(client: FlaskClient) -> None:
    page = client.get("/tools").text  # still layout.html

    assert page.index("jquery") < page.index('id="content"')
    assert "htmx.min.js" in page
