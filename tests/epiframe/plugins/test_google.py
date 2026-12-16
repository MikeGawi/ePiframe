import json
from pathlib import Path

import pytest
from google.auth.transport.requests import AuthorizedSession

from epiframe.plugins import google, network
from epiframe.plugins.google import (
    OAUTH_CLIENT,
    GoogleKeyError,
    key_file,
    oauth_client,
    service_account,
)
from tests.helpers.service_account import ACCOUNT, write_key

SCOPES = ("https://www.googleapis.com/auth/calendar.readonly",)


class Config:
    def get(self, name: str) -> str:
        assert name == google.DRIVE_KEY
        return "drive_key.json"

    def getint(self, name: str) -> int:
        raise AssertionError(name)


@pytest.mark.parametrize(
    ("own", "used"), [("", "drive_key.json"), ("my.json", "my.json")]
)
def test_key_file(own: str, used: str) -> None:
    assert key_file(own, Config()) == used


def test_service_account(tmp_path: Path) -> None:
    account = service_account(str(write_key(tmp_path / "key.json")), SCOPES, timeout=7)

    assert account.email == ACCOUNT
    assert isinstance(account.session, AuthorizedSession)
    assert account.session.credentials.scopes == list(SCOPES)
    adapter = account.session.get_adapter("https://www.googleapis.com/")
    assert isinstance(adapter, network._Adapter)
    assert adapter.timeout == 7


@pytest.mark.parametrize("content", [None, "{}", "[]", "null", "not json"])
def test_broken_key_file(tmp_path: Path, content: str | None) -> None:
    key = tmp_path / "key.json"
    if content is not None:
        key.write_text(content)

    with pytest.raises(GoogleKeyError, match=f"Can't read the key file {key}: "):
        service_account(str(key), SCOPES)


@pytest.mark.parametrize("kind", ["installed", "web"])
def test_oauth_client_file(tmp_path: Path, kind: str) -> None:
    key = tmp_path / "credentials.json"
    key.write_text(json.dumps({kind: {"client_id": "x"}}))

    with pytest.raises(GoogleKeyError) as raised:
        service_account(str(key), SCOPES)

    assert str(raised.value).endswith(OAUTH_CLIENT)
    assert oauth_client(str(key))
    assert not oauth_client(str(tmp_path / "missing.json"))
