from pathlib import Path
from unittest.mock import patch

import pytest
from flask.testing import FlaskClient

from epiframe.config import paths
from epiframe.core.releases import Release
from epiframe.users.store import Users
from epiframe.version import VERSION
from epiframe.web.app import WebUI
from epiframe.web.extensions import Level
from epiframe.web.notes import notes_html
from tests.epiframe.web.conftest import PASSWORD, MakeWeb, add_with_key
from tests.epiframe.web.test_levels import logged_in

RELEASE = Release("v9.0.0", "https://example.org/v9", "## New\n- **Big** thing")


def test_notes_html() -> None:
    text = (
        "## What's new\n"
        "- **Big** thing `x`\n"
        "* see [docs](https://example.org/a)\n"
        "\n"
        "Text <script>alert(1)</script> [bad](javascript:alert(1))\n"
        "- one more\n"
    )

    assert notes_html(text) == (
        '<h3 class="h6 mt-3">What&#39;s new</h3>'
        "<ul><li><strong>Big</strong> thing <code>x</code></li>"
        '<li>see <a href="https://example.org/a" target="_blank" rel="noopener">'
        "docs</a></li></ul>"
        "<p>Text &lt;script&gt;alert(1)&lt;/script&gt; [bad](javascript:alert(1))</p>"
        "<ul><li>one more</li></ul>"
    )
    assert notes_html("") == ""


@pytest.fixture
def secured(make_web: MakeWeb, users: Users) -> WebUI:
    """With an admin and a control user (named after their levels)."""
    for level in (Level.ADMIN, Level.CONTROL):
        add_with_key(users, level.text, PASSWORD, level)
    return make_web(login=True)


def tools_page(client: FlaskClient, *, installed: bool = True) -> str:
    with (
        patch("epiframe.web.pages.new_version", return_value=RELEASE),
        patch("epiframe.core.updater.installed", return_value=installed),
    ):
        return client.get("/tools").text


def test_tools_page_with_the_update(client: FlaskClient) -> None:
    page = tools_page(client)

    assert "What is new in v9.0.0" in page
    assert "<strong>Big</strong> thing" in page
    assert 'hx-get="/api/action=update"' in page
    assert 'data-state="/tools/update-state"' in page
    assert f'data-version="{VERSION}"' in page
    assert "js/update.js" in page
    assert "Or in a terminal" in page


def test_tools_page_without_the_update_unit(client: FlaskClient) -> None:
    page = tools_page(client, installed=False)

    assert 'hx-get="/api/action=update"' not in page
    assert "Update it in a terminal" in page
    assert "What is new in v9.0.0" in page


def test_update_button_only_for_admins(secured: WebUI) -> None:
    web = secured

    control = tools_page(logged_in(web.app.test_client(), Level.CONTROL))
    admin = tools_page(logged_in(web.app.test_client(), Level.ADMIN))

    assert "/api/action=update" not in control
    assert "/api/action=update" in admin


def test_update_state(secured: WebUI) -> None:
    web = secured
    Path(paths.UPDATE_STARTED_FILE).write_text("{}")
    admin = logged_in(web.app.test_client(), Level.ADMIN)

    with (
        patch("epiframe.core.updater.running", return_value=False),
        patch("epiframe.core.updater.log_tail", return_value="Fetching"),
    ):
        state = admin.get("/tools/update-state").json
        control = logged_in(web.app.test_client(), Level.CONTROL)
        refused = control.get("/tools/update-state").status_code

    assert state == {"running": True, "version": VERSION, "log": "Fetching"}
    assert refused == 403


@pytest.mark.parametrize("running", [True, False])
def test_update_state_without_the_mark(client: FlaskClient, running: bool) -> None:
    with (
        patch("epiframe.core.updater.running", return_value=running),
        patch("epiframe.core.updater.log_tail", return_value=""),
    ):
        state = client.get("/tools/update-state").get_json()

    assert state["running"] is running
