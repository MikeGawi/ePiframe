import os
from http import HTTPStatus
from pathlib import Path

import pytest
from flask import Flask, render_template_string
from flask.testing import FlaskClient

from epiframe.service.frame import Frame
from epiframe.version import VERSION
from epiframe.web.app import WebUI
from epiframe.web.fragments import LogPart, read_log
from tests.epiframe.web.conftest import REPOSITORY, MakeWeb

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


@pytest.mark.parametrize(
    "url",
    ["/", "/logs", "/stats", "/settings/Sources", "/tools", "/plugins", "/api-docs"],
)
def test_pages_without_jquery(client: FlaskClient, url: str) -> None:
    page = client.get(url).text

    assert "htmx.min.js" in page
    assert "js/jquery" not in page  # (the test's tmp path is on the plugins page)


def test_layout_of_plugin_pages_with_jquery(app: Flask) -> None:
    with app.test_request_context("/"):
        page = render_template_string('{% extends "layout.html" %}')

    # 1.x plugin pages extend layout.html and use jQuery in their content
    assert page.index("jquery") < page.index('id="content"')
    assert "htmx.min.js" in page


def test_ePiframe_pages_extend_base() -> None:
    for template in (REPOSITORY / "templates").glob("*.html"):
        assert '{% extends "layout.html" %}' not in template.read_text(), template.name


PAGES = ["/", "/logs", "/stats", "/settings", "/tools", "/plugins", "/api-docs"]


@pytest.mark.parametrize("url", PAGES)
def test_menu_colours_only_from_base(client: FlaskClient, url: str) -> None:
    page = client.get(url, follow_redirects=True).text  # /settings: its first tab

    # 1.x scripts made the active entry white (white on the 2.0 white entry)
    assert "link-light" not in page
    assert 'aria-current="page"' in page


# ---------------------------------------------------------------------- look


def logo_path(text: str) -> str:
    """The ``d`` of the (only) path of an SVG."""
    start = text.index('<path d="') + len('<path d="')
    return text[start : text.index('"', start)]


def test_favicon_is_the_logo() -> None:
    favicon = (REPOSITORY / "static" / "favicon.svg").read_text()
    macros = (REPOSITORY / "templates" / "_macros.html").read_text()

    assert logo_path(favicon) == logo_path(macros)


def test_favicons_and_fonts(client: FlaskClient) -> None:
    page = client.get("/").text

    assert "/static/favicon.svg" in page
    assert "/static/favicon.png" in page  # browsers without SVG icons
    assert client.get("/static/favicon.svg").status_code == HTTPStatus.OK
    css = client.get("/static/css/epiframe.css").text
    for font in (
        "inter-latin-wght-normal",
        "jetbrains-mono-latin-wght-normal",
        "quicksand-latin-wght-normal",
    ):
        assert f"fonts/{font}.woff2" in css
        assert (
            client.get(f"/static/css/fonts/{font}.woff2").status_code == HTTPStatus.OK
        )


def test_loader_is_the_logo() -> None:
    macros = (REPOSITORY / "templates" / "_macros.html").read_text()
    start = macros.index('class="loader-glyphs" d="') + len('class="loader-glyphs" d="')
    glyphs = macros[start : macros.index('"', start)]

    # "eπ" of the logo after its frame, from an absolute start point
    command, _start, rest = glyphs.split(" ", 2)
    assert command == "M"
    assert logo_path(macros).endswith(rest)


def test_loader_on_pages(client: FlaskClient) -> None:
    assert 'class="loader "' in client.get("/").text  # until the photos come
    stats = client.get("/stats").text
    assert 'id="stats-loading"' in stats
    assert 'class="loader "' in stats  # shown/hidden with its box by stats.js
    assert "loader.gif" not in stats
    drive = client.get("/drive").text
    assert 'class="loader htmx-indicator" id="drive-busy"' in drive
    assert 'hx-indicator="#drive-busy"' in drive


def test_uplot_vendored(client: FlaskClient) -> None:
    script = (REPOSITORY / "static" / "js" / "uPlot.iife.min.js").read_text()
    licence = (REPOSITORY / "static" / "js" / "uPlot-LICENSE.txt").read_text()

    assert script.startswith("/*! https://github.com/leeoniya/uPlot (v1.6.32) */")
    assert licence.startswith("The MIT License (MIT)")
    assert client.get("/static/css/uPlot.min.css").status_code == HTTPStatus.OK
    assert not (REPOSITORY / "static" / "js" / "flot").exists()


def test_rapidoc_vendored(client: FlaskClient) -> None:
    script = (REPOSITORY / "static" / "js" / "rapidoc-min.js").read_text()
    licence = (REPOSITORY / "static" / "js" / "rapidoc-LICENSE.txt").read_text()

    assert script.startswith("/*! RapiDoc 9.3.8 | Author - Mrinmoy Majumdar")
    assert licence.startswith("MIT License")
    # the licences of what the file bundles (its header points to it)
    assert (REPOSITORY / "static" / "js" / "rapidoc-min.js.LICENSE.txt").is_file()
    assert client.get("/static/js/rapidoc-min.js").status_code == HTTPStatus.OK


def test_chart_colours_in_both_themes(client: FlaskClient) -> None:
    css = client.get("/static/css/epiframe.css").text
    light, dark = css.split('[data-bs-theme="dark"] {', 1)

    for number in range(1, 5):
        assert f"--epf-chart-{number}:" in light
        assert f"--epf-chart-{number}:" in dark.split("}", 1)[0]
    script = client.get("/static/js/stats.js").text
    assert '"--epf-chart-" + (index + 1)' in script


# ------------------------------------------------------------------------ log


def write_log(frame: Frame, text: str) -> Path:
    path = Path(frame.config.get("log_files"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_log_start(tmp_path: Path) -> None:
    path = tmp_path / "log"
    path.write_text("one\ntwo\npart")

    assert read_log(path, None) == LogPart("one\ntwo\n", 0, 8, whole=True)


def test_log_start_with_the_tail(tmp_path: Path) -> None:
    path = tmp_path / "log"
    path.write_text("first line\nsecond\nthird\n")

    part = read_log(path, None, tail=10)

    assert part == LogPart("third\n", 18, 24, whole=True)  # complete lines only


def test_log_new_lines(tmp_path: Path) -> None:
    path = tmp_path / "log"
    path.write_text("one\ntwo\nthr")

    assert read_log(path, 4) == LogPart("two\n", 4, 8, whole=False)


@pytest.mark.parametrize("text", ["one\n", "one\npart"])
def test_log_without_new_lines(tmp_path: Path, text: str) -> None:
    path = tmp_path / "log"
    path.write_text(text)

    assert read_log(path, 4) is None


def test_log_of_a_new_day(tmp_path: Path) -> None:
    path = tmp_path / "log"
    path.write_text("new\n")

    assert read_log(path, 100) == LogPart("new\n", 0, 4, whole=True)


def test_log_missing(tmp_path: Path) -> None:
    assert read_log(tmp_path / "log", None) == LogPart("", 0, 0, whole=True)


def test_log_unreadable(tmp_path: Path) -> None:
    (tmp_path / "log").mkdir()  # a size, but no file to read

    assert read_log(tmp_path / "log", None) == LogPart("", 0, 0, whole=True)


def test_log_fragment(client: FlaskClient, frame: Frame) -> None:
    write_log(frame, "a <b>\n")

    answer = client.get("/_log", headers=HTMX).text

    assert '<div hx-swap-oob="innerHTML:#log">a &lt;b&gt;\n</div>' in answer
    assert 'hx-get="/_log?shown=6"' in answer
    assert 'hx-trigger="every 3s"' in answer


def test_log_fragment_appends(client: FlaskClient, frame: Frame) -> None:
    write_log(frame, "a\nb\n")

    answer = client.get("/_log?shown=2").text

    assert '<div hx-swap-oob="beforeend:#log">b\n</div>' in answer
    assert 'hx-get="/_log?shown=4"' in answer


def test_log_fragment_without_new_lines(client: FlaskClient, frame: Frame) -> None:
    write_log(frame, "a\n")

    assert client.get("/_log?shown=2").status_code == HTTPStatus.NO_CONTENT


def test_log_fragment_with_wrong_position(client: FlaskClient, frame: Frame) -> None:
    write_log(frame, "a\n")

    assert "innerHTML:#log" in client.get("/_log?shown=x").text


def test_log_page(client: FlaskClient) -> None:
    page = client.get("/logs").text

    assert 'hx-get="/_log"' in page
    assert 'hx-trigger="load, every 3s"' in page
    assert 'href="/api/get_log" download="epiframe.log"' in page
    assert "jquery" not in page
