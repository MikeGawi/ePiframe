from collections.abc import Iterator
from http import HTTPStatus
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from flask.testing import FlaskClient

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.core.releases import Release
from epiframe.service.frame import Frame, Trigger
from epiframe.uploads.queue import Options
from epiframe.version import VERSION
from epiframe.web import pages
from epiframe.web.app import WebUI
from epiframe.web.forms import label
from epiframe.web.pages import moved
from tests.epiframe.web.conftest import PASSWORD, MakeWeb


def flashes(client: FlaskClient) -> list[str]:
    with client.session_transaction() as session:
        return [message for _, message in session.get("_flashes", [])]


# -------------------------------------------------------------------- simple pages


@pytest.mark.parametrize(
    ("url", "text"),
    [
        ("/", "Drop photos here"),
        ("/tools", "Restart Service"),
        ("/logs", "get_log"),
        ("/stats", 'data-url="/api/get_stats"'),
    ],
)
def test_pages(client: FlaskClient, url: str, text: str) -> None:
    response = client.get(url)

    assert response.status_code == HTTPStatus.OK
    assert text in response.text


def test_back_to_the_top_on_every_page(client: FlaskClient) -> None:
    for url in ("/", "/settings/General", "/plugins"):
        page = client.get(url, follow_redirects=True).text
        assert 'id="to-top"' in page
        assert 'aria-label="Back to the top"' in page


def test_static_files_with_their_change_time(client: FlaskClient) -> None:
    page = client.get("/").text

    assert "/static/js/epiframe.js?v=" in page
    assert "/static/css/epiframe.css?v=" in page
    assert client.get("/static/js/epiframe.js?v=1").status_code == HTTPStatus.OK


def test_home_buttons(client: FlaskClient) -> None:
    page = client.get("/").text

    assert 'id="previous"' in page
    assert "/api/action=previous" in page
    assert 'id="next"' in page


def test_tools_buttons(client: FlaskClient) -> None:
    page = client.get("/tools").text

    assert 'id="next"' in page
    assert page.count('id="poweroff"') == 1  # apart from the other buttons
    assert page.count('id="storage"') == 1
    assert 'id="clean"' in page
    assert '<option value="3h">3 hours</option>' in page  # of the hold
    assert page.count('type="number"') == 1  # of longer
    assert page.count('type="text"') == 1  # of the message
    assert 'placeholder="What should the frame show?"' in page
    assert 'hx-get="/api/action=restart"' in page
    assert "hx-confirm=\"Are you sure you want to run 'Reboot'?\"" in page
    assert 'data-done="Power Off: requested."' in page
    assert "jquery" not in page


@pytest.mark.parametrize(
    ("release_available", "deb", "command"),
    [
        (False, False, None),
        (True, False, "sudo ./install.sh --update"),
        (True, True, "sudo /opt/epiframe/install.sh --update"),
    ],
)
def test_tools_update(
    client: FlaskClient, release_available: bool, deb: bool, command: str | None
) -> None:
    url = "https://github.com/MikeGawi/ePiframe/releases/tag/v9.0.0"
    release = Release("v9.0.0", url) if release_available else None
    with (
        patch("epiframe.web.pages.new_version", return_value=release),
        patch("epiframe.web.pages.deb_installed", return_value=deb),
    ):
        response = client.get("/tools")
    assert response.status_code == HTTPStatus.OK
    page = response.text
    assert ('id="update-title"' in page) is release_available
    assert page.count(url) == (1 if release_available else 0)
    if command:
        assert command in page
    assert ("install.sh --update" in page) is release_available
    steps = "https://mikegawi.github.io/ePiframe/install/#"
    anchor = "update-the-deb-package" if deb else "update"
    assert (f'href="{steps}{anchor}"' in page) is release_available


def test_stats_choices(client: FlaskClient) -> None:
    page = client.get("/stats").text

    # the first group and period are chosen; a group sends its metrics
    assert (
        'name="metrics" id="metrics-1" value="load1,load5,load15" autocomplete="off"'
        " checked>" in page
    )
    assert 'value="memory_total,memory_used,swap_total,swap_used"' in page
    assert 'name="period" id="period-1" value="day" autocomplete="off" checked>' in page
    assert ">24 h</label>" in page
    assert 'id="period-4" value="year" autocomplete="off">' in page
    assert ">Year</label>" in page


def test_stats_chart(client: FlaskClient) -> None:
    page = client.get("/stats").text

    assert "js/uPlot.iife.min.js" in page
    assert "css/uPlot.min.css" in page
    assert page.index("uPlot.iife.min.js") < page.index("js/stats.js")
    assert "jquery" not in page
    assert "flot" not in page


def test_unknown_page(client: FlaskClient) -> None:
    response = client.get("/dummy")

    assert response.status_code == HTTPStatus.NOT_FOUND  # 1.x: the home page
    assert "<html" in response.text.lower()


def test_login_page(secured: WebUI) -> None:
    response = secured.app.test_client().get("/login")

    assert response.status_code == HTTPStatus.OK
    assert "Remember me" in response.text


def test_login(secured: WebUI, user_key: str) -> None:
    client = secured.app.test_client()

    response = client.post(
        "/login",
        data={"username": "user", "password": PASSWORD, "remember": "1"},
        follow_redirects=True,
    )

    assert response.status_code == HTTPStatus.OK
    assert VERSION in response.text


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"username": "user", "password": "x"}, "Please check your login details"),
        ({"password": PASSWORD}, "Please fill in all required data!"),
    ],
)
def test_failed_login(
    secured: WebUI, user_key: str, data: dict[str, str], message: str
) -> None:
    client = secured.app.test_client()

    response = client.post("/login", data=data, follow_redirects=True)

    assert VERSION not in response.text
    assert message in response.text


# -------------------------------------------------------------------- upload page


def test_upload_page(
    client: FlaskClient, frame: Frame, triggers: list[Trigger]
) -> None:
    data = {
        "file": [(BytesIO(b"png"), "a.png"), (BytesIO(b"jpg"), "b.jpg")],
        "time": "30m",
        "caption": "Party",
        "keep": "1",
    }

    response = client.post("/_upload_photo", data=data)

    assert response.status_code == HTTPStatus.FOUND
    assert response.location == "/"
    first, second = frame.uploads.waiting()
    assert frame.uploads.path(first).read_bytes() == b"png"
    assert frame.uploads.path(second).read_bytes() == b"jpg"
    assert second.options == Options("30m", True, "Party")
    assert triggers == [Trigger.NEXT_PHOTO]
    assert flashes(client) == ["In the queue: number 2 (/next shows the next one now)"]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({}, "No file!"),
        ({"file": (BytesIO(b"x"), "a.txt")}, "Unknown file type 'a.txt'!"),
        (
            {"file": (BytesIO(b"x"), "a.jpg"), "time": "later"},
            "Wrong time 'later': use e.g. 30m, 2h, 1d or 18:00",
        ),
    ],
)
def test_upload_page_errors(
    client: FlaskClient, data: dict[str, object], message: str
) -> None:
    response = client.post("/_upload_photo", data=data)

    assert response.location == "/"
    assert flashes(client) == [message]


def test_upload_page_while_busy(
    client: FlaskClient, frame: Frame, triggers: list[Trigger]
) -> None:
    with frame.changing():  # it waits for the change that runs
        response = client.post(
            "/_upload_photo", data={"file": (BytesIO(b"png"), "a.png")}
        )

    assert response.location == "/"
    assert flashes(client) == ["Sending photo to display"]
    assert triggers == [Trigger.NEXT_PHOTO]


# ------------------------------------------------------------------------ API docs


CSP = "font-src 'self'; connect-src 'self'"


def test_api_docs_without_users(client: FlaskClient) -> None:
    response = client.get("/api-docs")
    page = response.text

    assert response.status_code == HTTPStatus.OK
    assert 'id="menu"' in page  # in the WebUI
    assert '<rapi-doc id="api-doc" class="api-doc api-doc-in-page' in page
    assert 'spec-url="/api/openapi.json"' in page
    assert 'allow-spec-url-load="false"' in page
    assert page.index("js/api-docs.js") < page.index("js/rapidoc-min.js")
    assert "the API needs no key" in page
    assert 'allow-authentication="false"' in page  # no users: the API is open
    assert 'href="/api-docs/public" target="_blank"' in page
    assert response.headers["Content-Security-Policy"] == CSP


def test_api_docs_use_the_login(secured: WebUI, user_key: str) -> None:
    client = secured.app.test_client()
    client.post("/login", data={"username": "user", "password": PASSWORD})

    for address in ("/api-docs", "/api-docs/public"):
        page = client.get(address).text
        assert user_key not in page
        assert 'allow-authentication="true"' in page
        assert 'name="csrf-token"' in page  # sent by "Try"
    assert "uses your login" in client.get("/api-docs").text


def test_api_docs_need_the_login(secured: WebUI) -> None:
    response = secured.app.test_client().get("/api-docs")

    assert response.status_code == HTTPStatus.FOUND
    assert response.location.startswith("/login")


def test_public_api_docs(secured: WebUI) -> None:
    response = secured.app.test_client().get("/api-docs/public")
    page = response.text

    assert response.status_code == HTTPStatus.OK  # without the login
    assert 'id="menu"' not in page  # the whole page is RapiDoc
    assert '<rapi-doc id="api-doc" class="api-doc api-doc-full"' in page
    assert 'slot="nav-logo"' in page
    assert 'allow-authentication="true"' in page  # the key is entered there
    assert response.headers["Content-Security-Policy"] == CSP


def test_public_api_docs_without_users(client: FlaskClient) -> None:
    page = client.get("/api-docs/public").text

    assert 'allow-authentication="false"' in page


@pytest.mark.parametrize("dark", ["0", "1"])
def test_api_docs_theme(make_web: MakeWeb, dark: str) -> None:
    client = make_web(dark_theme=dark).app.test_client()
    theme = "dark" if dark == "1" else "light"

    for url in ("/api-docs", "/api-docs/public"):
        assert f'theme="{theme}"' in client.get(url).text


def test_api_in_the_menu(client: FlaskClient) -> None:
    page = client.get("/api-docs").text

    lower = page[page.index("<hr/>") :]  # below the pages: API, GitHub, Log out
    assert lower.index('href="/api-docs"') < lower.index("github.com/MikeGawi")
    assert '<i class="bi bi-braces"></i>' in lower
    assert 'class="nav-link api-menu active" aria-current="page"' in lower
    assert 'class="nav-link api-menu link-body-emphasis"' in client.get("/tools").text


# ------------------------------------------------------------------------ settings


def test_settings_home(client: FlaskClient) -> None:
    response = client.get("/settings")

    assert response.location == "/settings/Sources"


def test_settings_pages(client: FlaskClient) -> None:
    config = ConfigManager(paths.CONFIG_FILE_DEFAULT, paths.CONFIG_FILE_DEFAULT)
    for section in config.get_sections():
        page = client.get(f"/settings/{section}").text
        for name in config.get_section_properties(section):
            assert label(config, name) in page


def test_settings_page(client: FlaskClient) -> None:
    page = client.get("/settings/Display").text

    assert "jquery" not in page
    assert "js/settings.js" in page
    assert (
        '<a class="nav-link active" href="/settings/Display" aria-current="page">'
        "Display</a>" in page
    )
    assert '<a class="nav-link" href="/settings/Sources">Sources</a>' in page
    assert 'name="action" value="save"' in page
    assert 'name="reset" value="slide_interval"' in page
    assert 'id="slide_interval-help"' in page  # the help is shown, no tooltip
    assert "Not saved yet" in page
    assert "data-bs-toggle" not in page


def test_dependent_entry_on_the_page(client: FlaskClient) -> None:
    page = client.get("/settings/Telegram bot").text

    # chat_id is used with use_telebot (off by default)
    assert 'class="setting setting-dependent inactive" data-entry="chat_id"' in page
    assert 'data-depends-on="use_telebot"' in page
    assert "nobody can control the bot" in page


def test_restart_entries_are_marked(client: FlaskClient) -> None:
    page = client.get("/settings/Web interface").text

    assert "Entries marked <strong>Restart</strong>" in page
    assert 'data-restart="true"' in page


def test_unsaved_changes_are_shown(client: FlaskClient, frame: Frame) -> None:
    assert "Some changes are not saved yet" not in client.get("/settings/Display").text

    client.post("/settings/Display", data={"slide_interval": "1200"})
    page = client.get("/settings/Display").text

    assert "Some changes are not saved yet" in page
    assert "slide_interval=1200" not in frame.config_file.read_text()
    client.post("/settings/Display", data={"slide_interval": "1200", "action": "save"})
    assert "Some changes are not saved yet" not in client.get("/settings/Display").text


@pytest.fixture
def csrf_client(make_web: MakeWeb) -> FlaskClient:
    web = make_web()
    web.app.config["WTF_CSRF_ENABLED"] = True
    return web.app.test_client()


def page_token(page: str) -> str:
    start = page.index('name="csrf_token" type="hidden" value="')
    start += len('name="csrf_token" type="hidden" value="')
    return page[start : page.index('"', start)]


def test_settings_need_the_token(csrf_client: FlaskClient, frame: Frame) -> None:
    form = {"slide_interval": "1200", "action": "save"}

    response = csrf_client.post("/settings/Display", data=form)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert "slide_interval=1200" not in frame.config_file.read_text()


def test_settings_with_the_token(csrf_client: FlaskClient, frame: Frame) -> None:
    token = page_token(csrf_client.get("/settings/Display").text)
    form = {"slide_interval": "1200", "action": "save", "csrf_token": token}

    response = csrf_client.post("/settings/Display", data=form)

    assert response.status_code == HTTPStatus.FOUND
    assert "slide_interval=1200" in frame.config_file.read_text()


def test_import_needs_the_token(csrf_client: FlaskClient) -> None:
    data: dict[str, Any] = {"file": (BytesIO(b"[General]\n"), "x.cfg")}

    assert csrf_client.post("/import", data=data).status_code == HTTPStatus.BAD_REQUEST
    page = csrf_client.get("/settings/Sources").text
    token = page[page.index('name="csrf_token" value="') + 25 :].split('"', 1)[0]
    data = {"file": (BytesIO(b"[General]\n"), "x.cfg"), "csrf_token": token}
    assert csrf_client.post("/import", data=data).status_code == HTTPStatus.FOUND


def test_unknown_settings_section(client: FlaskClient) -> None:
    assert client.get("/settings/Nothing").status_code == HTTPStatus.NOT_FOUND


def test_save_settings(client: FlaskClient, frame: Frame) -> None:
    form = {"slide_interval": "1200", "action": "save"}

    response = client.post("/settings/Display", data=form)

    assert response.location == "/settings/Display"
    assert "slide_interval=1200" in frame.config_file.read_text()


def test_export(client: FlaskClient, frame: Frame) -> None:
    response = client.get("/export")

    assert response.status_code == HTTPStatus.OK
    assert response.data == frame.config_file.read_bytes()
    assert "attachment; filename=config.cfg" in response.headers["Content-Disposition"]
    response.close()


def test_import(client: FlaskClient, frame: Frame, tmp_path: Path) -> None:
    exported = tmp_path / "exported.cfg"
    exported.write_bytes(frame.config_file.read_bytes())
    config = ConfigManager(exported, paths.CONFIG_FILE_DEFAULT)
    config.set("slide_interval", "900")
    config.save()

    response = client.post(
        "/import", data={"file": (BytesIO(exported.read_bytes()), "x.cfg")}
    )

    assert response.location == "/settings"
    assert flashes(client) == ["File has been imported successfully!"]
    assert frame.config.get("slide_interval") == "900"


def test_import_of_a_wrong_file(client: FlaskClient, frame: Frame) -> None:
    before = frame.config_file.read_text()
    data = {"file": (BytesIO(b"[General]\nslide_interval=x\n"), "x.cfg")}

    client.post("/import", data=data)

    assert flashes(client)[0].startswith("Error importing settings file: ")
    assert frame.config_file.read_text() == before


def test_settings_with_errors_are_not_saved(client: FlaskClient, frame: Frame) -> None:
    form = {"convert_bin_path": "/missing/convert", "action": "save"}

    client.post("/settings/General", data=form)
    page = client.get("/settings/General").text

    assert "/missing/convert" not in frame.config_file.read_text()
    assert "convert_bin_path configuration entry path does not exist!" in page


def test_import_without_file(client: FlaskClient) -> None:
    response = client.post("/import")

    assert response.location == "/settings"
    assert flashes(client) == ["No settings file!"]


# ------------------------------------------------------------------------- plugins


def test_no_plugins(client: FlaskClient, frame: Frame) -> None:
    page = client.get("/plugins").text

    assert "No plugins installed" in page
    assert "https://github.com/MikeGawi/ePiframe_plugin" in page
    assert str(frame.plugins.directory) in page  # where to copy a plugin
    assert "sudo ./install.sh --plugins" in page
    assert "js/jquery" not in page


def test_plugins_that_arent_loaded_are_listed(make_web: MakeWeb) -> None:
    web = make_web()
    web.frame.plugins.not_loaded["newer"] = "it needs ePiframe 9.0 or newer"
    client = web.app.test_client()

    for url in ("/plugins", "/plugins/tiles"):
        page = client.get(url).text

        assert 'id="plugins-not-loaded"' in page
        assert "<code>newer</code>: it needs ePiframe 9.0 or newer" in page


def test_no_list_when_all_are_loaded(make_web: MakeWeb) -> None:
    page = make_web(plugins=True).app.test_client().get("/plugins/order").text

    assert 'id="plugins-not-loaded"' not in page


@pytest.fixture
def plugin_web(make_web: MakeWeb) -> Iterator[WebUI]:
    web = make_web(plugins=True)
    manager = web.frame.plugins
    original = manager.read_order()  # tests/plugins/order.cfg
    yield web
    manager.save_order(original)


@pytest.fixture
def plugin_client(plugin_web: WebUI) -> FlaskClient:
    return plugin_web.app.test_client()


def test_plugin_pages(plugin_web: WebUI, plugin_client: FlaskClient) -> None:
    for plugin in plugin_web.frame.plugins.plugins:
        for section in plugin.config.get_sections():
            page = plugin_client.get(f"/plugins/{plugin.folder}/{section}")
            assert page.status_code == HTTPStatus.OK
            for name in plugin.config.get_section_properties(section):
                assert label(plugin.config, name) in page.text


def test_first_plugin_by_default(plugin_web: WebUI, plugin_client: FlaskClient) -> None:
    first = plugin_web.frame.plugins.plugins[0]

    response = plugin_client.get("/plugins")

    assert response.location == f"/plugins/{first.folder}"
    page = plugin_client.get(response.location).text
    assert "Is Enabled" in page  # its first section


def test_plugin_page(plugin_client: FlaskClient) -> None:
    page = plugin_client.get("/plugins/plugin1").text

    assert "jquery" not in page
    assert '<h2 class="h5 mb-0">Plugin1</h2>' in page
    assert "Test Plugin1" in page  # description
    assert "<dd>Author Name</dd>" in page
    assert "Plugin site URL and documentation" in page
    assert "Additional info, license, etc." in page
    assert 'href="/plugins/plugin1" aria-current="page"' in page
    assert 'href="/plugins/order"' in page
    assert 'id="settings-form"' in page


def test_plugin_site_link(plugin_web: WebUI, plugin_client: FlaskClient) -> None:
    plugin = next(p for p in plugin_web.frame.plugins.plugins if p.folder == "plugin1")
    with patch.object(type(plugin), "site", "https://example.org/plugin1"):
        page = plugin_client.get("/plugins/plugin1").text

    assert '<a href="https://example.org/plugin1" target="_blank"' in page


def test_unknown_plugin(plugin_client: FlaskClient) -> None:
    assert plugin_client.get("/plugins/nothing").status_code == HTTPStatus.NOT_FOUND
    response = plugin_client.get("/plugins/plugin1/Nothing")
    assert response.status_code == HTTPStatus.NOT_FOUND


def test_post_plugin_settings(plugin_client: FlaskClient) -> None:
    response = plugin_client.post("/plugins/plugin1")

    assert response.location == "/plugins/plugin1/General"


def test_plugin_settings_form(plugin_web: WebUI, plugin_client: FlaskClient) -> None:
    url = "/plugins/plugin1/General"
    plugin = next(p for p in plugin_web.frame.plugins.plugins if p.folder == "plugin1")
    before = plugin.config.path.read_text()  # a file of the repository

    plugin_client.post(url, data={})  # is_enabled not sent: unchecked (not saved)
    assert plugin.config.get("is_enabled") == "0"
    assert "Some changes are not saved yet" in plugin_client.get(url).text
    plugin_client.post(url, data={"action": "cancel"})

    assert plugin.config.get("is_enabled") == "1"
    assert plugin.config.path.read_text() == before


def test_plugin_order_page(plugin_web: WebUI, plugin_client: FlaskClient) -> None:
    order = plugin_web.frame.plugins.read_order()

    page = plugin_client.get("/plugins/order").text

    assert 'name="csrf_token" value="' in page
    entry = '<div class="small text-body-secondary font-monospace text-truncate">'
    assert f"{entry}{order[0]}</div>" in page
    assert 'name="move" value="0:up"\n\t\t\t\t\t\ttitle="Move up"' in page
    assert page.count(' disabled><i class="bi bi-arrow-') == 2  # first up, last down
    assert "Sortable" not in page


def test_plugin_order_moves(plugin_web: WebUI, plugin_client: FlaskClient) -> None:
    manager = plugin_web.frame.plugins
    first, second, *rest = manager.read_order()

    response = plugin_client.post("/plugins/order", data={"move": "1:up"})

    assert response.location == "/plugins/order"
    assert manager.read_order() == [second, first, *rest]
    plugin_client.post("/plugins/order", data={"move": "0:down"})
    assert manager.read_order() == [first, second, *rest]


def test_plugin_order_defaults(plugin_web: WebUI, plugin_client: FlaskClient) -> None:
    manager = plugin_web.frame.plugins
    manager.save_order(list(reversed(manager.read_order())))

    plugin_client.post("/plugins/order", data={"action": "defaults"})

    assert manager.read_order() == sorted(manager.read_order())


def test_plugin_order_post_without_a_button(
    plugin_web: WebUI, plugin_client: FlaskClient
) -> None:
    manager = plugin_web.frame.plugins
    before = manager.read_order()

    response = plugin_client.post("/plugins/order", data={})

    assert response.location == "/plugins/order"
    assert manager.read_order() == before


def test_plugin_not_loaded_in_the_order(
    plugin_web: WebUI, plugin_client: FlaskClient
) -> None:
    manager = plugin_web.frame.plugins
    manager.save_order([*manager.read_order(), "tests.plugins.broken"])

    page = plugin_client.get("/plugins/order").text

    assert "not loaded" in page
    assert "tests.plugins.broken" in page


@pytest.mark.parametrize(
    ("move", "expected"),
    [
        ("0:down", ["b", "a", "c"]),
        ("2:up", ["a", "c", "b"]),
        ("0:up", ["a", "b", "c"]),  # already first
        ("2:down", ["a", "b", "c"]),
        ("9:up", ["a", "b", "c"]),
        ("x:up", ["a", "b", "c"]),
        ("1:left", ["a", "b", "c"]),
        ("1", ["a", "b", "c"]),
    ],
)
def test_moved(move: str, expected: list[str]) -> None:
    assert moved(["a", "b", "c"], move) == expected


MARGINS = {
    "safe_margin_left": "20",
    "safe_margin_top": "10",
    "safe_margin_right": "30",
    "safe_margin_bottom": "15",
}


def test_calibration_page(client: FlaskClient) -> None:
    response = client.get("/calibrate-display")
    assert response.status_code == HTTPStatus.OK
    assert "Calibrate display margins" in response.text
    assert 'name="safe_margin_left" value="0"' in response.text
    assert "not saved" not in response.text


def test_calibration_link(client: FlaskClient) -> None:
    assert 'id="calibrate-display"' in client.get("/settings/Display").text
    assert 'id="calibrate-display"' not in client.get("/settings/General").text


def test_calibration_requires_login(secured: WebUI) -> None:
    response = secured.app.test_client().get("/calibrate-display")
    assert response.location
    assert response.location.startswith("/login")


def test_calibration_saves_and_shows(
    client: FlaskClient, frame: Frame, triggers: list[Trigger]
) -> None:
    response = client.post(
        "/calibrate-display",
        data={**MARGINS, "safe_margin_image": "y", "action": "calibrate"},
        follow_redirects=True,
    )
    assert response.status_code == HTTPStatus.OK
    assert "alert-success" in response.text
    assert 'name="safe_margin_left" value="20"' in response.text
    saved = ConfigManager(frame.config.path, paths.CONFIG_FILE_DEFAULT)
    assert saved.getint("safe_margin_left") == 20
    assert saved.getint("safe_margin_image") == 1
    assert not frame.config.unsaved
    assert triggers == [Trigger.CALIBRATE]


def test_calibration_switch_off(
    client: FlaskClient, frame: Frame, triggers: list[Trigger]
) -> None:
    frame.config.set("safe_margin_image", "1")
    frame.config.save()
    client.post("/calibrate-display", data={**MARGINS, "action": "calibrate"})
    assert frame.config.getint("safe_margin_image") == 0


@pytest.mark.parametrize(
    "change",
    [
        {"safe_margin_left": "-1"},
        {"safe_margin_right": "x"},
        {"safe_margin_left": "5000"},
    ],
)
def test_calibration_invalid_margins(
    client: FlaskClient, frame: Frame, triggers: list[Trigger], change: dict[str, str]
) -> None:
    before = frame.config.path.read_bytes()
    response = client.post(
        "/calibrate-display",
        data={**MARGINS, **change, "action": "calibrate"},
        follow_redirects=True,
    )
    assert "Not saved:" in response.text
    assert frame.config.path.read_bytes() == before
    assert not frame.config.unsaved
    assert frame.config.getint("safe_margin_top") == 0
    assert triggers == []


def test_calibration_needs_saved_settings(
    client: FlaskClient, frame: Frame, triggers: list[Trigger]
) -> None:
    frame.config.set("slide_interval", "1234")
    response = client.post(
        "/calibrate-display",
        data={**MARGINS, "action": "calibrate"},
        follow_redirects=True,
    )
    assert "Save or discard the changed settings first." in response.text
    assert "save or discard them" in response.text  # the page says it too
    assert frame.config.getint("safe_margin_left") == 0
    assert triggers == []


def test_calibration_done(
    client: FlaskClient, frame: Frame, triggers: list[Trigger]
) -> None:
    response = client.post("/calibrate-display", data={"action": "done"})
    assert response.status_code == HTTPStatus.FOUND
    assert triggers == [Trigger.REDISPLAY]


def test_calibration_unknown_action(client: FlaskClient) -> None:
    response = client.post("/calibrate-display", data={"action": "invalid"})
    assert response.status_code == HTTPStatus.BAD_REQUEST


def test_plugin_cadence(
    plugin_client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cadence_plugin1.cfg"  # not in the test plugins folder
    monkeypatch.setattr(pages, "cadence_file", lambda plugin: path)
    url = "/plugins/plugin1/source/cadence"

    page = plugin_client.get(url).text
    response = plugin_client.post(
        url,
        data={
            "action": "save",
            "cadence": "between",
            "every_photos": "4",
            "cadence_from": "sunset",
            "cadence_to": "-",
        },
    )

    assert 'href="/plugins/plugin1/source/cadence" aria-current="page"' in page
    assert "Every Photos" in page
    assert response.location == url
    assert "cadence=between" in path.read_text()


def test_cadence_of_a_disabled_plugin(
    plugin_client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pages, "cadence_file", lambda plugin: tmp_path / "c.cfg")

    response = plugin_client.get("/plugins/plugin3/source/cadence")  # is_enabled=0

    assert response.status_code == HTTPStatus.OK
    assert 'href="/plugins/plugin3/source/cadence" aria-current="page"' in response.text


def test_cadence_of_a_plugin_that_isnt_a_source(
    plugin_web: WebUI, plugin_client: FlaskClient
) -> None:
    plugin = next(p for p in plugin_web.frame.plugins.plugins if p.folder == "plugin1")
    with patch.object(type(plugin), "is_source", return_value=False):
        response = plugin_client.get("/plugins/plugin1/source/cadence")

    assert response.status_code == HTTPStatus.NOT_FOUND
