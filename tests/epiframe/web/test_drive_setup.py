import stat
from http import HTTPStatus
from io import BytesIO
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from epiframe.config import paths
from epiframe.config.manager import ConfigManager
from epiframe.sources.drive import FOLDER_TYPE, Drive, DriveFile
from epiframe.sources.drive_setup import FolderCheck, SetupReport
from epiframe.web.app import WebUI
from epiframe.web.drive_setup import EXTENSION, NO_KEY, DriveSetup, report_lines
from tests.helpers.fake_drive import ROOT, FakeDrive, folder, photo
from tests.helpers.service_account import ACCOUNT, write_key

HTMX = {"HX-Request": "true"}
LINK = f"https://drive.google.com/drive/folders/{ROOT}?usp=sharing"


@pytest.fixture
def fake() -> FakeDrive:
    fake = FakeDrive()
    fake.files[ROOT] = DriveFile(ROOT, "Photos", FOLDER_TYPE)
    fake.add(photo("a"), photo("b"), folder("2024"))
    return fake


@pytest.fixture
def connected(web: WebUI, fake: FakeDrive) -> list[str]:
    """Key files the page signed in with (to ``fake``)."""
    files: list[str] = []

    def connect(key_file: str) -> Drive:
        files.append(key_file)
        return fake

    setup: DriveSetup = web.app.extensions[EXTENSION]
    setup.connect = connect
    return files


@pytest.fixture
def key(tmp_path: Path) -> Path:
    """The stored key (``drive_key_file`` is relative to the frame folder)."""
    return write_key(tmp_path / "drive_key.json")


def upload(client: FlaskClient, content: bytes, name: str = "key.json") -> str:
    data = {"key": (BytesIO(content), name)}
    return client.post("/drive/key", data=data, headers=HTMX).text


def saved_config(tmp_path: Path) -> ConfigManager:
    return ConfigManager(tmp_path / "config.cfg", paths.CONFIG_FILE_DEFAULT)


# ------------------------------------------------------------------------ page


def test_page_without_key(client: FlaskClient) -> None:
    page = client.get("/drive").text

    assert "1. Create a service account key" in page
    assert "<details open>" in page
    assert "https://console.cloud.google.com/projectcreate" in page
    assert "No key yet." in page
    assert "its e-mail is shown after the key upload" in page
    assert 'class="nav-link' in page  # the WebUI frame


def test_page_with_key(client: FlaskClient, key: Path) -> None:
    page = client.get("/drive").text

    assert f'Key of <strong class="text-break">{ACCOUNT}</strong>' in page
    assert f"share each photo folder with {ACCOUNT} as Viewer" in page
    assert "<details>" in page


def test_page_with_a_broken_key(client: FlaskClient, tmp_path: Path) -> None:
    (tmp_path / "drive_key.json").write_text("{}")

    page = client.get("/drive").text

    assert "This is not a Google service account key file!" in page


def test_page_shows_the_settings(make_web: object, tmp_path: Path) -> None:
    web = make_web(use_drive="1", drive_folders=ROOT)  # type: ignore[operator]

    page = web.app.test_client().get("/drive").text

    assert f'value="{ROOT}"' in page
    assert "The Google Drive source is enabled." in page


def test_page_needs_the_login(secured: WebUI) -> None:
    response = secured.app.test_client().get("/drive")

    assert response.status_code == HTTPStatus.FOUND
    assert response.location.startswith("/login")


def test_changes_need_htmx(client: FlaskClient) -> None:
    response = client.post("/drive/save", data={"folders": ROOT})

    assert response.status_code == HTTPStatus.BAD_REQUEST


def test_settings_link_to_the_page(client: FlaskClient) -> None:
    sources = client.get("/settings/Sources").text
    general = client.get("/settings/General").text

    assert 'href="/drive" id="drive-setup"' in sources
    assert "drive-setup" not in general


# ------------------------------------------------------------------------- key


def test_upload_key(client: FlaskClient, tmp_path: Path) -> None:
    content = write_key(tmp_path / "downloaded.json").read_bytes()

    answer = upload(client, content)

    stored = tmp_path / "drive_key.json"
    assert stored.read_bytes() == content
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    assert f"Key of {ACCOUNT} saved." in answer
    assert 'id="drive-share" hx-swap-oob="true"' in answer
    assert f"with {ACCOUNT} as Viewer" in answer


def test_upload_key_with_bom(client: FlaskClient, tmp_path: Path) -> None:
    content = write_key(tmp_path / "downloaded.json").read_bytes()

    answer = upload(client, b"\xef\xbb\xbf" + content)

    assert f"Key of {ACCOUNT} saved." in answer


@pytest.mark.parametrize(
    ("content", "error"),
    [
        (b'{"installed": {}}', "This is an OAuth client file"),
        (b"not json", "The key file is not JSON!"),
        (b"\xff\xfe", "The key file is not a text file!"),
        (b" " * (64 * 1024 + 1), "This file is too big"),
    ],
)
def test_upload_wrong_key(
    client: FlaskClient, tmp_path: Path, content: bytes, error: str
) -> None:
    answer = upload(client, content)

    assert error in answer
    assert "alert-danger" in answer
    assert not (tmp_path / "drive_key.json").exists()


def test_upload_without_file(client: FlaskClient) -> None:
    answer = client.post("/drive/key", data={}, headers=HTMX).text

    assert "No key file!" in answer


def test_failed_upload_keeps_the_key(client: FlaskClient, key: Path) -> None:
    answer = upload(client, b"not json")

    assert "The key file is not JSON!" in answer
    assert f'Key of <strong class="text-break">{ACCOUNT}</strong>' in answer


# ----------------------------------------------------------------------- check


def check(client: FlaskClient, folders: str) -> str:
    return client.post("/drive/check", data={"folders": folders}, headers=HTMX).text


def test_check(client: FlaskClient, key: Path, connected: list[str]) -> None:
    answer = check(client, LINK)

    assert "Access OK." in answer
    assert "<strong>Photos</strong>" in answer
    assert "2 photos and 1 subfolders directly in it" in answer
    assert connected == ["drive_key.json"]


def test_check_of_a_folder_not_shared(
    client: FlaskClient, key: Path, connected: list[str]
) -> None:
    answer = check(client, f"{LINK},other-folder-01")

    assert "Not everything can be read yet." in answer
    assert f"share it with {ACCOUNT} as Viewer" in answer


def test_check_without_key(client: FlaskClient, connected: list[str]) -> None:
    answer = check(client, LINK)

    assert NO_KEY in answer
    assert connected == []


def test_check_with_a_key_google_cannot_use(
    client: FlaskClient, web: WebUI, key: Path
) -> None:
    def connect(key_file: str) -> Drive:
        raise ConnectionError("network down")

    web.app.extensions[EXTENSION].connect = connect

    answer = check(client, LINK)

    assert "network down" in answer


def test_check_without_folders(client: FlaskClient, key: Path) -> None:
    answer = check(client, " ")

    assert "No Google Drive folder ID or link!" in answer


# ------------------------------------------------------------------------ save


def test_save(client: FlaskClient, tmp_path: Path, key: Path) -> None:
    answer = client.post(
        "/drive/save", data={"folders": f"{LINK}, {LINK}"}, headers=HTMX
    ).text

    config = saved_config(tmp_path)
    assert config.get("use_drive") == "1"
    assert config.get("drive_folders") == ROOT
    assert config.get("drive_key_file") == "drive_key.json"
    assert "Saved. The Google Drive source is enabled." in answer


def test_save_without_folders(client: FlaskClient, tmp_path: Path) -> None:
    answer = client.post("/drive/save", data={"folders": ""}, headers=HTMX).text

    assert "No Google Drive folder ID or link!" in answer
    assert saved_config(tmp_path).get("use_drive") == "0"


# ---------------------------------------------------------------- report text


def test_report_lines() -> None:
    report = SetupReport(
        ACCOUNT,
        (
            FolderCheck(ROOT, "Photos", 2, 1),
            FolderCheck("other", problem="Not found or not shared."),
        ),
        "No connection to Google.",
    )

    assert report_lines(report) == [
        f"  [OK] Photos ({ROOT}): 2 photos and 1 subfolders directly in it",
        "  [!!] other: Not found or not shared.",
        "  [!!] No connection to Google.",
    ]
