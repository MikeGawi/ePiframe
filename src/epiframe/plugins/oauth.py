"""Logging a plugin in to a service with OAuth 2 (e.g. Spotify), without a server.

The frame has no address the service could send the user back to, so the
login pastes it: the plugin page of the WebUI (*Log in*) opens the login page
of the service (``authorize_url`` with PKCE and a ``state``); after the login
the browser goes to ``redirect_uri`` (registered in the app of the service,
e.g. ``http://127.0.0.1:8888/callback``), which doesn't open, and the user
pastes that address into the page: :meth:`OAuthLogin.finish` takes the code from
it and gets the tokens.

The tokens are kept in ``oauth_token.json`` in the plugin folder (only the
owner may read it; not in ``config.cfg``, so not in the support bundle nor on
the settings pages) and :meth:`OAuthLogin.access_token` refreshes the access
token when it expires. When the service refuses the refresh (the access was
taken back), :class:`LoginNeeded` says to log in again: report it with
``report_problem(str(error), notify_after=timedelta())``. A service whose
logins last a fixed time (``Provider.login_days``, e.g. 180 for Spotify: the
refreshes don't extend it) gives :meth:`OAuthLogin.login_ends`, so the plugin
can ask for a new login before it ends.

A plugin offers the login with the hook
:meth:`~epiframe.plugins.base.Plugin.oauth_login`.
"""

import base64
import hashlib
import json
import os
import secrets
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from epiframe.core.files import write_text_atomic
from epiframe.plugins.network import new_session, redact

TOKEN_FILE = "oauth_token.json"  # noqa: S105 (a file name)
PENDING_FILE = ".oauth_pending.json"
EARLY = 60  # seconds before the expiry an access token is refreshed
PENDING_TIME = 30 * 60  # seconds a started login may be finished in
PRIVATE = 0o600
DAY = 24 * 3600  # seconds


class LoginError(Exception):
    """The login failed (says why and what to do)."""


class LoginNeeded(LoginError):
    """No usable login: the user logs in (again) on the plugin page."""


@dataclass(frozen=True)
class Provider:
    """The OAuth 2 endpoints of a service and the app of the user there."""

    name: str  # e.g. "Spotify"
    authorize_url: str
    token_url: str
    client_id: str
    redirect_uri: str
    scopes: tuple[str, ...] = ()
    client_secret: str = ""  # empty: a public client (PKCE only)
    extra: dict[str, str] = field(default_factory=dict)  # of the login address
    login_days: int = 0  # how long a login lasts (0: until it is taken back)


@dataclass(frozen=True)
class Token:
    access_token: str
    expires_at: float  # epoch
    refresh_token: str = ""
    scope: str = ""
    logged_in_at: float = 0.0  # epoch of the login (0: unknown, older files)

    def expired(self, now: float) -> bool:
        return now >= self.expires_at - EARLY


def _private_write(path: Path, data: dict[str, Any]) -> None:
    write_text_atomic(path, json.dumps(data))
    os.chmod(path, PRIVATE)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class OAuthLogin:
    """The login of a plugin (in its ``folder``) to ``provider``."""

    def __init__(
        self,
        provider: Provider,
        folder: Path,
        session: requests.Session | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.provider = provider
        self.token_file = Path(folder) / TOKEN_FILE
        self.pending_file = Path(folder) / PENDING_FILE
        self.session = session or new_session()
        self.clock = clock

    # ------------------------------------------------------------ the login

    def start(self) -> str:
        """The address of the login page (a new ``state`` and PKCE verifier)."""
        state = secrets.token_urlsafe(16)
        verifier = secrets.token_urlsafe(64)
        _private_write(
            self.pending_file,
            {"state": state, "verifier": verifier, "started": self.clock()},
        )
        provider = self.provider
        query = {
            "response_type": "code",
            "client_id": provider.client_id,
            "redirect_uri": provider.redirect_uri,
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": _challenge(verifier),
            **({"scope": " ".join(provider.scopes)} if provider.scopes else {}),
            **provider.extra,
        }
        return f"{provider.authorize_url}?{urlencode(query)}"

    def finish(self, address: str) -> Token:
        """Get the tokens with the code of the pasted ``address``; raises
        :class:`LoginError`."""
        pending = self._pending()
        query = parse_qs(urlsplit(address.strip()).query)
        if "error" in query:
            raise LoginError(f"{self.provider.name} refused: {query['error'][0]}")
        if query.get("state", [""])[0] != pending["state"]:
            raise LoginError(
                "This address isn't of the last login: paste the whole address"
                " of the page opened after the login, or log in again"
            )
        code = query.get("code", [""])[0]
        if not code:
            raise LoginError("No code in the address: paste the whole address")
        token = self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.provider.redirect_uri,
                "code_verifier": pending["verifier"],
            },
            logged_in_at=self.clock(),
        )
        self.pending_file.unlink(missing_ok=True)
        return token

    def _pending(self) -> dict[str, Any]:
        pending = _read(self.pending_file)
        started = pending.get("started", 0) if pending else 0
        if not pending or self.clock() - float(started) > PENDING_TIME:
            raise LoginError("The login has expired: start it again (Log in)")
        return pending

    # ------------------------------------------------------------ the tokens

    @property
    def token(self) -> Token | None:
        data = _read(self.token_file)
        try:
            return Token(**data) if data else None
        except TypeError:
            return None

    @property
    def logged_in(self) -> bool:
        return self.token is not None

    def logout(self) -> None:
        self.token_file.unlink(missing_ok=True)

    def login_ends(self) -> datetime | None:
        """When the login ends (``Provider.login_days`` after it); ``None``: not
        logged in, logins that don't end, or the time of the login unknown."""
        token, days = self.token, self.provider.login_days
        if token is None or not (days and token.logged_in_at):
            return None
        end = token.logged_in_at + days * DAY
        return datetime.fromtimestamp(end).astimezone()

    def access_token(self) -> str:
        """A valid access token (refreshed when it expires); raises
        :class:`LoginNeeded` or :class:`LoginError` (no connection)."""
        token = self.token
        if token is None:
            raise LoginNeeded(self._again("Not logged in"))
        if not token.expired(self.clock()):
            return token.access_token
        if not token.refresh_token:
            raise LoginNeeded(self._again("The login has expired"))
        data = {"grant_type": "refresh_token", "refresh_token": token.refresh_token}
        refreshed = self._token(data, token.refresh_token, token.logged_in_at)
        return refreshed.access_token

    def _again(self, reason: str) -> str:
        return f"{reason}: log in to {self.provider.name} on the plugin page"

    def _token(
        self, data: dict[str, str], refresh_token: str = "", logged_in_at: float = 0.0
    ) -> Token:
        """Ask ``token_url`` for the tokens, keep them; raises
        :class:`LoginError` (:class:`LoginNeeded`: the grant isn't valid)."""
        answer = self._post(data)
        try:
            token = Token(
                str(answer["access_token"]),
                self.clock() + float(answer.get("expires_in", 3600)),
                # a refresh may keep the refresh token
                str(answer.get("refresh_token") or refresh_token),
                str(answer.get("scope", "")),
                logged_in_at,
            )
        except (KeyError, TypeError, ValueError) as error:
            raise LoginError(f"{self.provider.name} gave no token") from error
        _private_write(self.token_file, asdict(token))
        return token

    def _post(self, data: dict[str, str]) -> dict[str, Any]:
        """The answer of ``token_url`` to ``data`` with the client's ID (and
        secret); raises :class:`LoginError`."""
        provider = self.provider
        form = {"client_id": provider.client_id, **data}
        if provider.client_secret:
            form["client_secret"] = provider.client_secret
        try:
            response = self.session.post(provider.token_url, data=form)
            answer = response.json()
        except (requests.RequestException, ValueError) as error:
            hidden = redact(
                str(error), [v for k, v in form.items() if k != "grant_type"]
            )
            raise LoginError(f"No answer from {provider.name}: {hidden}") from error
        return self._checked(response, answer)

    def _checked(self, response: requests.Response, answer: Any) -> dict[str, Any]:
        name = self.provider.name
        if not isinstance(answer, dict):
            raise LoginError(f"{name} gave no token")
        if answer.get("error") == "invalid_grant":
            raise LoginNeeded(self._again("The login is no longer valid"))
        if not response.ok:
            reason = answer.get("error_description") or answer.get("error")
            raise LoginError(f"{name} refused the login: {reason}")
        return answer
