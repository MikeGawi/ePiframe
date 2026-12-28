import socket
import threading
from http import HTTPStatus
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from flask.testing import FlaskClient

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.sources.drive import FOLDER_TYPE, Drive, DriveFile
from epiframe.web import drive_setup_server
from epiframe.web.drive_setup_server import (
    DONE_TEXT,
    WRONG_LINK,
    SetupServer,
    lan_address,
    say_now,
)
from tests.epiframe.web.conftest import REPOSITORY
from tests.helpers.fake_drive import ROOT, FakeDrive, photo
from tests.helpers.service_account import ACCOUNT, write_key

HTMX = {"HX-Request": "true"}


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ConfigManager:
    monkeypatch.chdir(tmp_path)  # drive_key.json is relative to the frame folder
    return ConfigManager(tmp_path / "config.cfg", paths.CONFIG_FILE_DEFAULT)


@pytest.fixture
def said() -> list[str]:
    return []


@pytest.fixture
def server(config: ConfigManager, said: list[str]) -> SetupServer:
    fake = FakeDrive()
    fake.files[ROOT] = DriveFile(ROOT, "Photos", FOLDER_TYPE)
    fake.add(photo("a"))

    def connect(key_file: str) -> Drive:
        return fake

    return SetupServer(config, said.append, connect, root=REPOSITORY)


@pytest.fixture
def client(server: SetupServer) -> FlaskClient:
    return server.app.test_client()


def enter(client: FlaskClient, server: SetupServer) -> None:
    response = client.get(f"/?token={server.token}")
    assert response.status_code == HTTPStatus.FOUND
    assert response.location == "/drive"


# ----------------------------------------------------------------------- access


def test_link_opens_the_page(
    client: FlaskClient, server: SetupServer, said: list[str]
) -> None:
    enter(client, server)

    page = client.get("/drive").text

    assert "Google Drive source setup" in page
    assert 'class="nav-link' not in page  # no WebUI menu
    assert "/static/js/htmx.min.js?v=" in page  # the change time
    assert said == ["The setup page was opened in a browser."]


def test_link_works_once(client: FlaskClient, server: SetupServer) -> None:
    enter(client, server)
    other = server.app.test_client()

    response = other.get(f"/?token={server.token}")

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert WRONG_LINK in response.text
    assert client.get("/").location == "/drive"  # the first browser stays in


@pytest.mark.parametrize("url", ["/?token=wrong", "/", "/drive"])
def test_without_the_token(client: FlaskClient, url: str) -> None:
    assert client.get(url).status_code == HTTPStatus.FORBIDDEN


def test_changes_without_the_token(client: FlaskClient, tmp_path: Path) -> None:
    data = {"key": (BytesIO(b"{}"), "key.json")}

    response = client.post("/drive/key", data=data, headers=HTMX)

    assert response.status_code == HTTPStatus.FORBIDDEN


def test_dark_theme(config: ConfigManager, server: SetupServer) -> None:
    config.set("dark_theme", "1")
    client = server.app.test_client()
    enter(client, server)

    assert 'data-bs-theme="dark"' in client.get("/drive").text


# ------------------------------------------------------------------------ setup


def test_setup(
    client: FlaskClient, server: SetupServer, said: list[str], tmp_path: Path
) -> None:
    enter(client, server)
    content = write_key(tmp_path / "downloaded.json").read_bytes()

    client.post("/drive/key", data={"key": (BytesIO(content), "k.json")}, headers=HTMX)
    client.post("/drive/check", data={"folders": ROOT}, headers=HTMX)
    answer = client.post("/drive/save", data={"folders": ROOT}, headers=HTMX).text

    assert DONE_TEXT in answer
    assert server.saved
    assert f"Key of {ACCOUNT} saved to drive_key.json" in said
    assert any("[OK] Photos" in line for line in said)
    assert said[-1].startswith("Saved to ")
    config = ConfigManager(tmp_path / "config.cfg", paths.CONFIG_FILE_DEFAULT)
    assert config.get("drive_folders") == ROOT


# ---------------------------------------------------------------------- serving


def test_links(server: SetupServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "gethostname", lambda: "frame")
    monkeypatch.setattr(drive_setup_server, "lan_address", lambda: "192.168.1.5")

    assert server.links(8123) == [
        f"http://frame.local:8123/?token={server.token}",
        f"http://192.168.1.5:8123/?token={server.token}",
    ]


def test_links_without_lan_address(
    server: SetupServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(drive_setup_server, "lan_address", lambda: None)

    assert len(server.links(8123)) == 1


def test_lan_address() -> None:
    address = lan_address()

    assert address is None or address.count(".") == 3


def test_lan_address_without_network(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = MagicMock()
    probe.return_value.__enter__.return_value.connect.side_effect = OSError
    monkeypatch.setattr(socket, "socket", probe)

    assert lan_address() is None


def test_run_until_the_timeout(server: SetupServer, said: list[str]) -> None:
    server.timeout = 0.2

    code = server.run("127.0.0.1")

    assert code == 1
    assert said[0].startswith("ePiframe - Google Drive source setup in a browser")
    assert any(f"/?token={server.token}" in line for line in said)
    assert said[-1] == "The setup link has expired, settings not saved."


def test_run_until_saved(
    server: SetupServer, said: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(drive_setup_server, "STOP_DELAY", 0.0)
    server.timeout = 30
    threading.Timer(0.2, server._saved).start()

    assert server.run("127.0.0.1") == 0


def test_run_until_ctrl_c(
    server: SetupServer, said: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = MagicMock(port=8123)
    fake.serve_forever.side_effect = KeyboardInterrupt
    monkeypatch.setattr(drive_setup_server, "make_server", lambda *a, **k: fake)

    assert server.run() == 1

    assert said[-1] == "\nSetup stopped, settings not saved."
    fake.server_close.assert_called_once()


def test_stop_before_serving(server: SetupServer) -> None:
    server._stop()  # nothing to stop yet


def test_say_now(capsys: pytest.CaptureFixture[str]) -> None:
    say_now("link")

    assert capsys.readouterr().out == "link\n"
