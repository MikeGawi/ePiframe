import io
import re
from pathlib import Path

import pytest
from flask.testing import FlaskClient

from epiframe.backup import crypto
from epiframe.backup.archive import unpack
from epiframe.backup.restore import Outcome, Plan
from epiframe.config import paths
from epiframe.service.frame import Frame
from epiframe.users.store import Users
from epiframe.web import backup_page
from epiframe.web.app import WebUI
from epiframe.web.backup_page import URL, WAIT, Waiting
from tests.epiframe.web.conftest import PASSWORD, MakeWeb


@pytest.fixture(autouse=True)
def before_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(crypto, "COST", 2**4)
    file = tmp_path / "before-restore.zip"
    monkeypatch.setattr(paths, "BEFORE_RESTORE_FILE", str(file))
    return file


def make(client: FlaskClient, **form: str) -> bytes:
    response = client.post(URL, data={"action": "make", **form})
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert "attachment" in response.headers["Content-Disposition"]
    return bytes(response.data)


def upload(client: FlaskClient, data: bytes, password: str = "") -> str:
    file = (io.BytesIO(data), "my.zip")
    form = {"action": "check", "password": password, "file": file}
    return client.post(URL, data=form, follow_redirects=True).text


def token(page: str) -> str:
    found = re.search(r'name="token" value="([^"]+)"', page)
    assert found
    return found[1]


def send(client: FlaskClient, **form: str) -> str:
    return client.post(URL, data=form, follow_redirects=True).text


def test_page(client: FlaskClient, frame: Frame) -> None:
    page = client.get(URL).text
    assert 'id="backup-make"' in page
    assert 'id="backup-check"' in page
    assert "Only with a WebUI user" in page
    assert "not in the backup, and" not in page
    frame.config.set("slide_interval", "999")
    assert "not in the backup, and" in client.get(URL).text


def test_link_in_the_settings(client: FlaskClient) -> None:
    assert 'id="full-backup"' in client.get("/settings/General").text


def test_make(client: FlaskClient) -> None:
    backup = unpack(make(client))
    assert "slide_interval" in backup.config
    assert not backup.logins


def test_make_encrypted(client: FlaskClient) -> None:
    data = make(client, password=PASSWORD, repeated=PASSWORD)
    assert crypto.encrypted(data)
    assert unpack(data, PASSWORD).config


def test_passwords_differ(client: FlaskClient) -> None:
    page = send(client, action="make", password="a", repeated="b")  # noqa: S106
    assert "the passwords differ" in page


def test_logins_need_a_user(client: FlaskClient, users: Users) -> None:
    page = send(client, action="make", logins="on")
    assert "without a WebUI user anyone in the network" in page
    users.add("ann", PASSWORD)
    assert "Only with a WebUI user" not in client.get(URL).text
    assert unpack(make(client, logins="on")).users


def test_restore(client: FlaskClient, frame: Frame, before_restore: Path) -> None:
    data = make(client, password=PASSWORD, repeated=PASSWORD)
    frame.config.set("slide_interval", "999")
    frame.config.save()

    page = upload(client, data, PASSWORD)
    assert "Restore this backup?" in page
    assert "Nothing is changed yet" in page
    assert 'id="backup-notes"' not in page
    assert frame.saved_config().getint("slide_interval") == 999

    page = send(client, action="restore", token=token(page))
    assert "The backup is restored" in page
    assert frame.config.getint("slide_interval") != 999
    assert before_restore.is_file()


def test_notes(client: FlaskClient, frame: Frame) -> None:
    text = frame.config_file.read_text()
    wrong = re.sub(r"(?m)^photo_convert_path=.*", "photo_convert_path=/no", text)
    frame.config_file.write_text(wrong)
    page = upload(client, make(client))
    assert 'id="backup-notes"' in page
    assert "photo_convert_path gets its default value" in page


def test_restart_for_the_plugins(
    make_web: MakeWeb, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web: WebUI = make_web()
    client = web.app.test_client()
    outcome = Outcome(tmp_path / "x.zip", ["one"], ["two"], {"three": "no"})
    monkeypatch.setattr(backup_page, "restore", lambda *_: outcome)
    page = upload(client, make(client))
    page = send(client, action="restore", token=token(page))
    assert "Plugin two installed" in page
    assert "Plugin three not installed: no" in page
    assert 'id="restart-waiting"' in page
    assert web.frame.plugins.waiting() == ["one", "two"]


def test_restored_once(client: FlaskClient) -> None:
    key = token(upload(client, make(client)))
    assert "The backup is restored" in send(client, action="restore", token=key)
    assert "checked backup is gone" in send(client, action="restore", token=key)


@pytest.mark.parametrize(
    ("password", "message"),
    [("", "its password is needed."), ("wrong", "Wrong password, or the backup")],
)
def test_password_of_the_file(client: FlaskClient, password: str, message: str) -> None:
    data = make(client, password=PASSWORD, repeated=PASSWORD)
    assert message in upload(client, data, password)


def test_no_file(client: FlaskClient) -> None:
    assert "Choose the file" in send(client, action="check")
    file = (io.BytesIO(b""), "")
    page = client.post(
        URL, data={"action": "check", "file": file}, follow_redirects=True
    )
    assert "Choose the file" in page.text


def test_wrong_action(client: FlaskClient) -> None:
    assert client.post(URL, data={"action": "x"}).status_code == 400


def test_waiting(client: FlaskClient) -> None:
    now = [0.0]
    waiting = Waiting(lambda: now[0])
    plan = Plan(unpack(make(client)), "", (), ())
    assert waiting.take("x") is None
    assert waiting.take(waiting.put(plan)) is plan
    waiting.put(plan)
    assert waiting.take("żółw") is None
    key = waiting.put(plan)
    now[0] = WAIT + 1
    assert waiting.take(key) is None
