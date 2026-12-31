import logging
import threading
from dataclasses import replace
from pathlib import Path

import pytest
import requests
import requests_mock as requests_mock_module
from flask.testing import FlaskClient

from epiframe.plugins import installer
from epiframe.plugins.catalog import CATALOG_URL, Service
from epiframe.plugins.installer import MARKER
from epiframe.web import installer_page
from epiframe.web.app import WebUI
from epiframe.web.extensions import Level
from tests.epiframe.plugins.test_installer import ENTRY, URL, archive, plugin_files
from tests.epiframe.web.conftest import MakeWeb
from tests.epiframe.web.test_levels import FORBIDDEN, OK, keys, logged_in

__all__ = ["keys"]  # the fixture

PAGE = "/plugins/install"
BIBLE = {
    "name": "Bible_ePiframe",
    "url": "https://github.com/motoxcrazy/Bible_ePiframe",
    "author": "motoxcrazy",
    "description": "A verse of the day",
    "types": ["overlay"],
    "services": [
        {"name": "OurManna", "url": "https://o.example", "key": True, "paid": True}
    ],
    "epiframe": "2.0",
}
CATALOG = {
    "plugins": [
        {**ENTRY.__dict__, "types": ["overlay"], "services": [], "epiframe": "2.0"},
        BIBLE,
        {
            **BIBLE,
            "name": "future_ePiframe",
            "url": "https://github.com/me/f",
            "epiframe": "9.0",
        },
    ]
}


@pytest.fixture
def catalog(requests_mock: requests_mock_module.Mocker) -> requests_mock_module.Mocker:
    requests_mock.get(CATALOG_URL, json=CATALOG)
    requests_mock.get(URL, content=archive(plugin_files()))
    return requests_mock


@pytest.fixture
def plugins_dir(web: WebUI) -> Path:
    return web.frame.plugins.directory


def install(client: FlaskClient, name: str = "decor_ePiframe", action: str = "install"):  # type: ignore[no-untyped-def]
    return client.post(
        PAGE, data={"action": action, "name": name}, follow_redirects=True
    )


@pytest.mark.usefixtures("catalog")
def test_page(client: FlaskClient, plugins_dir: Path) -> None:
    text = client.get(PAGE).text

    assert 'aria-current="page">\n\t\t\t<i class="bi bi-download' in text
    assert plugins_dir.as_posix() in text
    assert "decor_ePiframe" in text
    assert text.count('value="install"') == 2  # not the one for ePiframe 9.0
    assert "Can't be installed: it needs ePiframe 9.0 or newer" in text
    assert text.count("Not an official plugin") == 2
    assert "Install Bible_ePiframe by motoxcrazy?" in text
    assert "OurManna</a> (account or key) (paid)" in text
    assert "ePiframe 2.0+" in text
    assert 'value="remove"' not in text
    assert "sudo ./install.sh --plugins" in text
    assert 'href="/plugins/order"' not in text  # no plugins
    # the filters (static/js/plugin_install.js) and the data of each plugin
    assert 'id="plugin-filters"' in text
    assert '<option value="overlay">overlay</option>' in text
    assert 'data-installed="0" data-supported="0"' in text  # needs ePiframe 9.0
    assert "js/plugin_install.js" in text
    assert 'id="restart-waiting"' not in text  # nothing changed yet


@pytest.mark.usefixtures("catalog")
def test_filters_stay_after_a_button(client: FlaskClient) -> None:
    response = client.post(
        PAGE + "?q=decor&state=installed",
        data={"action": "remove", "name": "decor_ePiframe"},
    )

    assert response.status_code == 302
    assert response.location.endswith(f"{PAGE}?q=decor&state=installed")


@pytest.mark.parametrize(
    ("services", "kinds"),
    [
        ((), "none free"),
        ((Service("Free", "https://f", key=False, paid=False),), "free"),
        ((Service("Key", "https://k", key=True, paid=False),), "key"),
        ((Service("Paid", "https://p", key=False, paid=True),), "paid"),
    ],
)
def test_row_filter_data(services: tuple[Service, ...], kinds: str) -> None:
    entry = replace(ENTRY, types=("tile",), services=services)
    row = installer_page.Row(entry, None, "")

    assert row.services == kinds
    assert row.search.startswith(f"{ENTRY.name.lower()} ")
    assert " tile" in row.search


def test_no_catalog(
    client: FlaskClient, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(CATALOG_URL, exc=requests.ConnectionError("offline"))

    text = client.get(PAGE).text

    assert "The list can't be downloaded now" in text
    assert "offline" in text


def test_kept_catalog(
    client: FlaskClient, catalog: requests_mock_module.Mocker
) -> None:
    client.get(PAGE)
    catalog.get(CATALOG_URL, exc=requests.ConnectionError("offline"))

    text = client.get(PAGE).text

    assert "The list can't be updated now, it is the one of" in text
    assert "decor_ePiframe" in text


@pytest.mark.usefixtures("catalog")
def test_install_update_remove(
    client: FlaskClient, plugins_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")

    installed = install(client).text
    updated = install(client).text
    page = client.get(PAGE).text
    removed = install(client, action="remove").text
    plugins_page = client.get("/plugins").text

    assert "decor_ePiframe installed." in installed
    # the Restart now banner until the service is restarted, also when removed
    assert 'id="restart-waiting"' in installed
    assert "restart of the service:\n\t\t<code>decor_ePiframe</code>." in page
    assert 'hx-post="/plugins/restart"' in page
    assert "js/restart_waiting.js" in page
    assert "<code>decor_ePiframe</code>." in plugins_page
    assert "decor_ePiframe updated." in updated
    # the countdown once after each change, not on the next page
    for counting in (installed, updated, removed):
        assert 'id="restart-countdown" data-seconds="20"' in counting
        assert 'id="restart-later"' in counting
    assert 'id="restart-countdown"' not in page
    assert 'id="restart-later"' not in plugins_page
    assert "installed (1a2b3c4, " in page
    assert "Update decor_ePiframe to its newest version?" in page
    assert "Remove decor_ePiframe with its settings and data?" in page
    assert "decor_ePiframe removed." in removed
    assert not (plugins_dir / "decor_ePiframe").exists()
    who = "Without login (127.0.0.1)"
    assert [m for m in caplog.messages if m.startswith(who)] == [
        f"{who}: plugin decor_ePiframe installed (1a2b3c4)",
        f"{who}: plugin decor_ePiframe updated (1a2b3c4)",
        f"{who}: plugin decor_ePiframe removed",
    ]


def test_packages_needed(
    client: FlaskClient,
    catalog: requests_mock_module.Mocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog.get(URL, content=archive(plugin_files(**{"requirements.txt": "x\n"})))
    monkeypatch.setattr(installer, "deb_installed", lambda: True)

    text = install(client).text

    assert "needs Python packages (requirements.txt): run sudo dpkg-reconfigure" in text
    assert "decor_ePiframe installed. Restart the service" in text
    assert 'id="restart-countdown"' not in text  # the packages first


@pytest.mark.usefixtures("catalog")
def test_git_checkout(client: FlaskClient, plugins_dir: Path) -> None:
    folder = plugins_dir / "decor_ePiframe"
    (folder / ".git").mkdir(parents=True)
    (folder / "_plugin.py").write_text("")

    text = client.get(PAGE).text

    assert "A git checkout: update it with git" in text
    assert 'value="remove"' not in text
    assert "update it with git (git pull)" in install(client).text
    assert (folder / ".git").is_dir()


def test_failed_install(
    client: FlaskClient, catalog: requests_mock_module.Mocker
) -> None:
    catalog.get(URL, status_code=404)

    assert "decor_ePiframe: GitHub answered 404" in install(client).text


@pytest.mark.usefixtures("catalog")
@pytest.mark.parametrize(
    ("name", "action"),
    [("other", "install"), ("decor_ePiframe", "delete"), ("", "install")],
)
def test_wrong_request(client: FlaskClient, name: str, action: str) -> None:
    response = client.post(PAGE, data={"action": action, "name": name})

    assert response.status_code == 400


@pytest.mark.usefixtures("catalog")
def test_page_level(make_web: MakeWeb, keys: dict[Level, str]) -> None:
    web = make_web(login=True)
    for level, status in zip(Level, (FORBIDDEN, FORBIDDEN, OK), strict=True):
        assert logged_in(web.app.test_client(), level).get(PAGE).status_code == status


def test_links_to_the_page(make_web: MakeWeb) -> None:
    empty = make_web().app.test_client().get("/plugins").text
    client = make_web(plugins=True).app.test_client()
    settings = client.get("/plugins", follow_redirects=True).text
    tiles = client.get("/plugins/tiles").text

    assert 'class="btn btn-primary mb-4" href="/plugins/install"' in empty
    assert 'href="/plugins/install"' in settings
    assert 'href="/plugins/install"' in tiles


def test_marker_name() -> None:
    assert MARKER.startswith(".")  # not a module of the plugin


class FakeFrame:
    def __init__(self, busy: int) -> None:
        self.busy_times = busy
        self.restarted = 0

    @property
    def busy(self) -> bool:
        self.busy_times -= 1
        return self.busy_times >= 0

    def restart(self) -> None:
        self.restarted += 1


@pytest.mark.parametrize(("busy", "slept"), [(0, 0), (3, 3), (1000, 120)])
def test_restart_waits_for_the_photo_change(busy: int, slept: int) -> None:
    frame = FakeFrame(busy)
    sleeps: list[float] = []

    installer_page.restart_when_idle(frame, sleeps.append)  # type: ignore[arg-type]

    assert len(sleeps) == slept
    assert frame.restarted == 1


@pytest.mark.parametrize("busy", [False, True])
def test_restart(
    client: FlaskClient,
    web: WebUI,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    busy: bool,
) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")
    started: list[tuple[object, ...]] = []

    class Thread:
        def __init__(self, target: object, args: tuple[object, ...], **_: object):
            self.call = (target, *args)

        def start(self) -> None:
            started.append(self.call)

    monkeypatch.setattr(threading, "Thread", Thread)
    monkeypatch.setattr(type(web.frame), "busy", property(lambda _: busy))

    response = client.post("/plugins/restart")

    assert response.status_code == 202
    assert started == [(installer_page.restart_when_idle, web.frame)]
    assert "service restart to load the plugins" in caplog.text
    assert ("waits for the end of the photo change" in caplog.text) is busy


def test_restart_level(make_web: MakeWeb, keys: dict[Level, str]) -> None:
    web = make_web(login=True)
    for level in (Level.VIEWER, Level.CONTROL):
        response = logged_in(web.app.test_client(), level).post("/plugins/restart")
        assert response.status_code == FORBIDDEN
