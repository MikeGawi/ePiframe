import json
from dataclasses import asdict, replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests_mock as requests_mock_module
from flask.testing import FlaskClient

from epiframe.plugins.base import Plugin
from epiframe.plugins.oauth import OAuthLogin, Provider, Token
from epiframe.plugins.problems import ProblemStore
from epiframe.web.app import WebUI
from tests.epiframe.web.conftest import MakeWeb

TOKEN_URL = "https://accounts.example.com/api/token"  # noqa: S105 (an address)
REDIRECT = "http://127.0.0.1:8888/callback"
PROVIDER = Provider(
    "Music", "https://accounts.example.com/authorize", TOKEN_URL, "id", REDIRECT
)


@pytest.fixture
def web(make_web: MakeWeb) -> WebUI:
    return make_web(plugins=True)


@pytest.fixture
def plugin(web: WebUI) -> Plugin:
    return web.frame.plugins.plugins[0]


@pytest.fixture
def login(
    plugin: Plugin, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> OAuthLogin:
    login = OAuthLogin(PROVIDER, tmp_path)
    monkeypatch.setattr(type(plugin), "oauth_login", lambda self: login)
    return login


def page(plugin: Plugin) -> str:
    return f"/plugins/{plugin.folder}/oauth/login"


@pytest.mark.usefixtures("login")
def test_login_tab_and_page(client: FlaskClient, plugin: Plugin) -> None:
    settings = client.get(f"/plugins/{plugin.folder}").get_data(as_text=True)
    response = client.get(page(plugin))
    text = response.get_data(as_text=True)

    assert f'href="{page(plugin)}"' in settings
    assert response.status_code == 200
    assert "Not logged in to Music" in text
    assert REDIRECT in text
    assert 'name="action" value="start"' in text
    assert 'value="logout"' not in text
    assert 'aria-current="page">\n\t\t\t\t<i class="bi bi-box-arrow-in-right' in text


def test_no_login_tab(client: FlaskClient, plugin: Plugin) -> None:
    settings = client.get(f"/plugins/{plugin.folder}").get_data(as_text=True)

    assert "/oauth/login" not in settings
    assert client.get(page(plugin)).status_code == 404
    assert client.get("/plugins/missing/oauth/login").status_code == 404


def test_login_not_possible_yet(
    client: FlaskClient,
    plugin: Plugin,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(type(plugin), "oauth_login", lambda self: None)
    text = client.get(page(plugin)).get_data(as_text=True)

    def broken(self: Plugin) -> OAuthLogin:
        raise ValueError("no client ID")

    monkeypatch.setattr(type(plugin), "oauth_login", broken)
    broken_text = client.get(page(plugin)).get_data(as_text=True)

    assert "The login isn't possible yet" in text
    assert "The login isn't possible yet" in broken_text
    assert "No login: ValueError(&#39;no client ID&#39;)" not in broken_text
    assert "No login: ValueError('no client ID')" in caplog.text
    assert client.post(page(plugin), data={"action": "start"}).status_code == 409


def test_start_opens_the_login_page(
    client: FlaskClient, plugin: Plugin, login: OAuthLogin
) -> None:
    response = client.post(page(plugin), data={"action": "start"})

    assert response.status_code == 302
    assert response.location.startswith(PROVIDER.authorize_url + "?")
    assert login.pending_file.exists()


def test_finish_and_logout(
    client: FlaskClient,
    plugin: Plugin,
    login: OAuthLogin,
    requests_mock: requests_mock_module.Mocker,
) -> None:
    started = client.post(page(plugin), data={"action": "start"}).location
    state = parse_qs(urlsplit(started).query)["state"][0]
    requests_mock.post(TOKEN_URL, json={"access_token": "a", "refresh_token": "r"})
    plugin.report_problem("Not logged in")

    response = client.post(
        page(plugin),
        data={"action": "finish", "address": f"{REDIRECT}?code=c&state={state}"},
        follow_redirects=True,
    )
    text = response.get_data(as_text=True)

    assert "Logged in to Music." in text
    assert 'value="logout"' in text
    assert login.logged_in
    assert ProblemStore().problems() == {}

    response = client.post(
        page(plugin), data={"action": "logout"}, follow_redirects=True
    )
    assert "Logged out of Music." in response.get_data(as_text=True)
    assert not login.logged_in


def test_end_of_the_login(
    client: FlaskClient,
    plugin: Plugin,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    login = OAuthLogin(replace(PROVIDER, login_days=180), tmp_path)
    monkeypatch.setattr(type(plugin), "oauth_login", lambda self: login)
    login.token_file.write_text(
        json.dumps(asdict(Token("a", 0.0, "r", logged_in_at=1_780_000_000.0)))
    )

    text = client.get(page(plugin)).get_data(as_text=True)

    assert "until 24.11.2026: Music asks for a new login then" in text


@pytest.mark.usefixtures("login")
def test_finish_refused(client: FlaskClient, plugin: Plugin) -> None:
    response = client.post(
        page(plugin),
        data={"action": "finish", "address": f"{REDIRECT}?code=c&state=x"},
        follow_redirects=True,
    )

    assert "The login has expired: start it again" in response.get_data(as_text=True)


@pytest.mark.usefixtures("login")
def test_other_action(client: FlaskClient, plugin: Plugin) -> None:
    response = client.post(page(plugin), data={"action": "x"})

    assert response.status_code == 302
    assert response.location.endswith(page(plugin))
