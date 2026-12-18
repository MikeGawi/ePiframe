import base64
import hashlib
import json
import stat
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
import requests_mock as requests_mock_module

from epiframe.plugins import oauth
from epiframe.plugins.oauth import (
    PENDING_TIME,
    LoginError,
    LoginNeeded,
    OAuthLogin,
    Provider,
    Token,
)

TOKEN_URL = "https://accounts.example.com/api/token"  # noqa: S105 (an address)
REDIRECT = "http://127.0.0.1:8888/callback"
PROVIDER = Provider(
    "Music",
    "https://accounts.example.com/authorize",
    TOKEN_URL,
    "client-1",
    REDIRECT,
    scopes=("read", "play"),
    extra={"show_dialog": "true"},
)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def login(tmp_path: Path, clock: Clock) -> OAuthLogin:
    return OAuthLogin(PROVIDER, tmp_path, requests.Session(), clock)


def query_of(address: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(address).query).items()}


def form_of(mocker: requests_mock_module.Mocker) -> dict[str, str]:
    return query_of("?" + str(mocker.request_history[-1].text))


def test_start(login: OAuthLogin) -> None:
    address = login.start()

    assert address.startswith(PROVIDER.authorize_url + "?")
    query = query_of(address)
    pending = json.loads(login.pending_file.read_text())
    digest = hashlib.sha256(pending["verifier"].encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    assert query == {
        "response_type": "code",
        "client_id": "client-1",
        "redirect_uri": REDIRECT,
        "state": pending["state"],
        "code_challenge_method": "S256",
        "code_challenge": challenge,
        "scope": "read play",
        "show_dialog": "true",
    }
    assert stat.S_IMODE(login.pending_file.stat().st_mode) == 0o600


def test_start_without_scopes(tmp_path: Path) -> None:
    provider = Provider("X", "https://x/a", "https://x/t", "id", REDIRECT)

    assert "scope" not in query_of(OAuthLogin(provider, tmp_path).start())


def finish_address(login: OAuthLogin, code: str = "the-code") -> str:
    state = query_of(login.start())["state"]
    return f"  {REDIRECT}?code={code}&state={state}  "


def test_finish(
    login: OAuthLogin, clock: Clock, requests_mock: requests_mock_module.Mocker
) -> None:
    address = finish_address(login)
    verifier = json.loads(login.pending_file.read_text())["verifier"]
    requests_mock.post(
        TOKEN_URL,
        json={
            "access_token": "acc",
            "expires_in": 3600,
            "refresh_token": "ref",
            "scope": "read",
        },
    )

    token = login.finish(address)

    assert token == Token("acc", clock.now + 3600, "ref", "read", clock.now)
    assert login.token == token
    assert login.logged_in
    assert not login.pending_file.exists()
    assert stat.S_IMODE(login.token_file.stat().st_mode) == 0o600
    assert form_of(requests_mock) == {
        "client_id": "client-1",
        "grant_type": "authorization_code",
        "code": "the-code",
        "redirect_uri": REDIRECT,
        "code_verifier": verifier,
    }


def test_finish_with_a_client_secret(
    tmp_path: Path, requests_mock: requests_mock_module.Mocker
) -> None:
    provider = Provider(
        "X",
        "https://x/a",
        TOKEN_URL,
        "id",
        REDIRECT,
        client_secret="s",  # noqa: S106
    )
    login = OAuthLogin(provider, tmp_path)
    requests_mock.post(TOKEN_URL, json={"access_token": "a"})

    login.finish(finish_address(login))

    assert form_of(requests_mock)["client_secret"] == "s"  # noqa: S105
    assert login.token is not None
    assert login.token.refresh_token == ""


@pytest.mark.parametrize(
    ("address", "message"),
    [
        (f"{REDIRECT}?error=access_denied&state=x", "Music refused: access_denied"),
        (f"{REDIRECT}?code=c&state=other", "isn't of the last login"),
        ("", "isn't of the last login"),
    ],
)
def test_finish_refused(login: OAuthLogin, address: str, message: str) -> None:
    login.start()

    with pytest.raises(LoginError, match=message):
        login.finish(address)


def test_finish_without_code(login: OAuthLogin) -> None:
    state = query_of(login.start())["state"]

    with pytest.raises(LoginError, match="No code in the address"):
        login.finish(f"{REDIRECT}?state={state}")


def test_finish_without_start(login: OAuthLogin) -> None:
    with pytest.raises(LoginError, match="The login has expired: start it again"):
        login.finish(f"{REDIRECT}?code=c&state=s")


def test_finish_too_late(login: OAuthLogin, clock: Clock) -> None:
    address = finish_address(login)
    clock.now += PENDING_TIME + 1

    with pytest.raises(LoginError, match="The login has expired"):
        login.finish(address)


@pytest.mark.parametrize(
    ("answer", "status", "expected"),
    [
        ({"error": "invalid_grant"}, 400, (LoginNeeded, "no longer valid: log in")),
        (
            {"error": "invalid_client", "error_description": "Bad client"},
            400,
            (LoginError, "Music refused the login: Bad client"),
        ),
        ({"error": "server_error"}, 500, (LoginError, "refused the login: server_")),
        ({"token_type": "Bearer"}, 200, (LoginError, "Music gave no token")),
        ({"access_token": "a", "expires_in": "soon"}, 200, (LoginError, "gave no")),
        (["a"], 200, (LoginError, "Music gave no token")),
    ],
)
def test_token_answers(
    login: OAuthLogin,
    requests_mock: requests_mock_module.Mocker,
    answer: object,
    status: int,
    expected: tuple[type[Exception], str],
) -> None:
    address = finish_address(login)
    requests_mock.post(TOKEN_URL, json=answer, status_code=status)

    error, message = expected
    with pytest.raises(error, match=message):
        login.finish(address)
    assert login.token is None


def test_token_without_connection(
    login: OAuthLogin, requests_mock: requests_mock_module.Mocker
) -> None:
    address = finish_address(login, code="secret-code")
    requests_mock.post(
        TOKEN_URL, exc=requests.ConnectionError("refused with secret-code")
    )

    with pytest.raises(LoginError, match="No answer from Music") as raised:
        login.finish(address)
    assert "secret-code" not in str(raised.value)


def test_token_not_json(
    login: OAuthLogin, requests_mock: requests_mock_module.Mocker
) -> None:
    address = finish_address(login)
    requests_mock.post(TOKEN_URL, text="<html>")

    with pytest.raises(LoginError, match="No answer from Music"):
        login.finish(address)


def save(login: OAuthLogin, token: Token) -> None:
    oauth._private_write(login.token_file, token.__dict__)


def test_access_token_valid(login: OAuthLogin, clock: Clock) -> None:
    save(login, Token("acc", clock.now + 120, "ref"))

    assert login.access_token() == "acc"


def test_access_token_refreshed(
    login: OAuthLogin, clock: Clock, requests_mock: requests_mock_module.Mocker
) -> None:
    save(login, Token("old", clock.now + 30, "ref", logged_in_at=5.0))  # expires soon
    requests_mock.post(TOKEN_URL, json={"access_token": "new", "expires_in": 600})

    assert login.access_token() == "new"
    assert login.token == Token("new", clock.now + 600, "ref", logged_in_at=5.0)
    assert form_of(requests_mock) == {
        "client_id": "client-1",
        "grant_type": "refresh_token",
        "refresh_token": "ref",
    }


def test_login_ends(tmp_path: Path, clock: Clock) -> None:
    login = OAuthLogin(replace(PROVIDER, login_days=180), tmp_path, clock=clock)
    assert login.login_ends() is None  # not logged in
    save(login, Token("acc", clock.now, "ref"))
    assert login.login_ends() is None  # the time of the login unknown
    save(login, Token("acc", clock.now, "ref", logged_in_at=clock.now))

    ends = login.login_ends()

    assert ends is not None
    assert ends.timestamp() == clock.now + 180 * 24 * 3600
    assert ends.tzinfo is not None


def test_logins_that_do_not_end(login: OAuthLogin, clock: Clock) -> None:
    save(login, Token("acc", clock.now, "ref", logged_in_at=clock.now))

    assert login.login_ends() is None


def test_access_token_new_refresh_token(
    login: OAuthLogin, clock: Clock, requests_mock: requests_mock_module.Mocker
) -> None:
    save(login, Token("old", clock.now, "ref"))
    requests_mock.post(TOKEN_URL, json={"access_token": "n", "refresh_token": "r2"})

    login.access_token()

    assert login.token is not None
    assert login.token.refresh_token == "r2"  # noqa: S105


def test_access_token_not_logged_in(login: OAuthLogin) -> None:
    with pytest.raises(LoginNeeded, match="Not logged in: log in to Music on the"):
        login.access_token()


def test_access_token_expired_without_refresh(login: OAuthLogin, clock: Clock) -> None:
    save(login, Token("old", clock.now))

    with pytest.raises(LoginNeeded, match="The login has expired: log in"):
        login.access_token()


@pytest.mark.parametrize("text", ["", "[]", "{", '{"access_token": "a"}'])
def test_damaged_token_file(login: OAuthLogin, text: str) -> None:
    login.token_file.write_text(text)

    assert login.token is None


def test_logout(login: OAuthLogin, clock: Clock) -> None:
    save(login, Token("acc", clock.now + 120))
    login.logout()
    login.logout()  # nothing to forget

    assert not login.logged_in


def test_default_session_and_clock(tmp_path: Path) -> None:
    login = OAuthLogin(PROVIDER, tmp_path)

    assert str(login.session.headers["User-Agent"]).startswith("ePiframe/")
    assert login.clock() > 0
