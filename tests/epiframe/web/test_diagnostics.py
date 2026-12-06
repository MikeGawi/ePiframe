import io
import zipfile
from http import HTTPStatus

import pytest
from flask.testing import FlaskClient

from epiframe.config.manager import ConfigManager
from epiframe.core import system
from epiframe.diagnostics import bundle, doctor
from epiframe.diagnostics.frame import configuration
from epiframe.diagnostics.model import Check, Level, Report, Result, diagnose
from epiframe.service.frame import Frame
from epiframe.web.app import WebUI
from tests.epiframe.web.conftest import Checker

HTMX = {"HX-Request": "true"}
RESULTS = [
    Result("Display", "SPI", Level.ERROR, "Not enabled", "Enable <SPI>."),
    Result("Display", "I2C", Level.SKIPPED, "Used by Pimoroni displays only"),
    Result("Network", "Internet", Level.OK, "Connected"),
]
REPORT = Report("v2.1.0", 1764946000, Level.ERROR, RESULTS)


@pytest.fixture
def configs(monkeypatch: pytest.MonkeyPatch) -> list[ConfigManager]:
    """The configurations the checks ran with (they return :data:`REPORT`)."""
    calls: list[ConfigManager] = []

    def run(config: ConfigManager) -> Report:
        calls.append(config)
        return REPORT

    monkeypatch.setattr(doctor, "run", run)
    return calls


def test_menu_entry(client: FlaskClient) -> None:
    page = client.get("/diagnostics").text

    assert 'href="/diagnostics" class="nav-link diagnostics-menu active"' in page


def test_page_runs_the_checks_when_asked(
    client: FlaskClient, configs: list[ConfigManager]
) -> None:
    response = client.get("/diagnostics")

    assert response.status_code == HTTPStatus.OK
    page = response.text
    # they take a while on a Pi Zero: not when the page opens
    assert 'hx-trigger="load"' not in page
    assert configs == []
    assert page.count('hx-get="/_diagnostics"') == 2  # Run diagnostics, Run again
    assert page.count('hx-indicator="#diagnostics-loader"') == 2
    assert 'id="diagnostics-start"' in page
    # Run again: disabled until the checks have run
    again = page[page.index('id="diagnostics-again"') :]
    assert again[: again.index(">")].endswith(" disabled")
    assert "hx-swap-oob" not in page


def test_results_enable_run_again(
    client: FlaskClient, configs: list[ConfigManager]
) -> None:
    page = client.get("/_diagnostics", headers=HTMX).text

    again = page[page.index('<button class="btn btn-sm') :]
    tag = again[: again.index(">")]
    assert 'id="diagnostics-again"' in tag
    assert 'hx-swap-oob="true"' in tag
    assert not tag.endswith(" disabled")


def test_results(
    client: FlaskClient, frame: Frame, configs: list[ConfigManager]
) -> None:
    response = client.get("/_diagnostics", headers=HTMX)

    assert response.status_code == HTTPStatus.OK
    page = response.text
    assert "<html" not in page
    assert "1 problem" in page
    assert 'class="alert alert-danger' in page
    assert page.index(">Display</h2>") < page.index(">Network</h2>")
    assert page.index(">SPI<") < page.index(">I2C<") < page.index(">Internet<")
    assert "diagnostics-error" in page
    assert "diagnostics-skipped" in page
    assert "Enable &lt;SPI&gt;." in page  # escaped
    assert configs == [frame.config]


def test_results_of_a_real_check(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    checks = [Check("Configuration", "Configuration", configuration)]
    monkeypatch.setattr(doctor, "run", lambda config: diagnose(config, checks))

    page = client.get("/_diagnostics", headers=HTMX).text

    assert "Everything is OK" in page
    assert 'class="alert alert-success' in page
    assert "diagnostics-ok" in page


def test_get_diagnostics(
    client: FlaskClient, check: Checker, configs: list[ConfigManager]
) -> None:
    response = client.get("/api/get_diagnostics")

    assert response.status_code == HTTPStatus.OK
    assert check(response, "/api/get_diagnostics") == {
        "version": "v2.1.0",
        "time": 1764946000,
        "level": "error",
        "results": [
            {
                "group": "Display",
                "name": "SPI",
                "level": "error",
                "message": "Not enabled",
                "hint": "Enable <SPI>.",
            },
            {
                "group": "Display",
                "name": "I2C",
                "level": "skipped",
                "message": "Used by Pimoroni displays only",
                "hint": "",
            },
            {
                "group": "Network",
                "name": "Internet",
                "level": "ok",
                "message": "Connected",
                "hint": "",
            },
        ],
    }


def test_support_bundle(
    client: FlaskClient,
    frame: Frame,
    configs: list[ConfigManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(system, "output", lambda command: None)  # no journal
    frame.config.set("apikey", "weather-key")

    response = client.get("/api/get_support_bundle")

    assert response.status_code == HTTPStatus.OK
    assert response.mimetype == "application/zip"
    assert response.headers["Content-Disposition"] == (
        f'attachment; filename="{bundle.file_name(REPORT.time)}"'
    )
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        assert "diagnostics.json" in archive.namelist()
        assert "weather-key" not in archive.read("config.cfg").decode()
    assert configs == [frame.config]


def test_page_links_the_support_bundle(client: FlaskClient) -> None:
    assert 'href="/api/get_support_bundle"' in client.get("/diagnostics").text


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/diagnostics", HTTPStatus.FOUND),
        ("/_diagnostics", HTTPStatus.FOUND),
        ("/api/get_diagnostics", HTTPStatus.UNAUTHORIZED),
        ("/api/get_support_bundle", HTTPStatus.UNAUTHORIZED),
    ],
)
def test_login_needed(
    secured: WebUI, configs: list[ConfigManager], path: str, status: int
) -> None:
    response = secured.app.test_client().get(path)

    assert response.status_code == status
    assert configs == []
