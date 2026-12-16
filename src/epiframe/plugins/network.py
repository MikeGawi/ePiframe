"""HTTP for plugins: time limits, retries, the last data offline, no secrets in logs.

- :func:`prepare` / :func:`new_session`: a ``requests`` session (also an
  existing one, e.g. google-auth's ``AuthorizedSession``) that gives every
  request a time limit and tries a ``GET`` again after a connection error or an
  answer 429 / 5xx (after 1 s, 2 s: a plugin's refresh shares its thread with
  the other plugins, so a long ``Retry-After`` isn't waited for);
- :func:`get_json`: the JSON of an address; the errors are
  :class:`NetworkError` (:class:`HttpError` with the status) with the keys and
  tokens of the address hidden (:func:`redact`);
- :class:`DataCache` and :func:`fetch_json`: the last data in a file of the
  plugin with its time and ETag (an unchanged answer, 304, isn't downloaded);
  without a connection the kept data come back with the error, to draw with
  "as of" (:func:`epiframe.tiles.names.as_of_text`) and to report
  (:meth:`epiframe.plugins.base.Plugin.report_problem`).

The loggers of the plugins hide the secrets of addresses too
(:class:`SecretFilter`).
"""

import json
import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from epiframe.core.files import write_text_atomic
from epiframe.version import VERSION

TIMEOUT = 30  # seconds of a request
RETRIES = 2  # more tries of a GET
BACKOFF = 1.0  # seconds before the first retry, doubled for the next one
RETRY_STATUS = (429, 500, 502, 503, 504)
USER_AGENT = f"ePiframe/{VERSION}"
HIDDEN = "***"
# names of address parameters with secrets
SECRET_NAMES = (
    "key",
    "api_key",
    "apikey",
    "appid",
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "client_secret",
    "secret",
    "password",
    "code",
    "code_verifier",
    "signature",
    "sig",
)
SHORTEST_SECRET = 4  # shorter given secrets aren't hidden (they would hide words)
_PARAMETER = re.compile(
    rf"([?&;](?:{'|'.join(SECRET_NAMES)})=)[^&#\s\"']*", re.IGNORECASE
)
_BEARER = re.compile(r"(Bearer\s+)[\w.~+/-]+=*", re.IGNORECASE)
_USER_INFO = re.compile(r"(://)[^/@\s]+@")
LONGEST_TEXT = 200  # characters of an error answer in a message

S = TypeVar("S", bound=requests.Session)


class NetworkError(Exception):
    """A request failed (the message has no secrets)."""


class HttpError(NetworkError):
    """The server answered an error ``status``."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """``text`` with the secrets of addresses (``?key=...``, ``Bearer ...``,
    ``user:password@``) and the ``secrets`` given hidden."""
    text = _PARAMETER.sub(rf"\1{HIDDEN}", text)
    text = _BEARER.sub(rf"\1{HIDDEN}", text)
    text = _USER_INFO.sub(rf"\1{HIDDEN}@", text)
    for secret in secrets:
        if len(secret) >= SHORTEST_SECRET:
            text = text.replace(secret, HIDDEN)
    return text


class SecretFilter(logging.Filter):
    """Hides the secrets of addresses in the log records (:func:`redact`)."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        hidden = redact(message)
        if hidden != message:
            record.msg, record.args = hidden, None
        return True


def without_secrets(logger: logging.Logger) -> logging.Logger:
    """``logger`` with a :class:`SecretFilter` (added once)."""
    if not any(isinstance(item, SecretFilter) for item in logger.filters):
        logger.addFilter(SecretFilter())
    return logger


class _Adapter(HTTPAdapter):
    """Retries and a time limit for the requests without their own."""

    def __init__(self, timeout: float, retries: int) -> None:
        retry = Retry(
            total=retries,
            backoff_factor=BACKOFF / 2,  # urllib3 waits factor * 2 ** (retry)
            status_forcelist=RETRY_STATUS,
            allowed_methods=("GET", "HEAD"),
            respect_retry_after_header=False,
            raise_on_status=False,
        )
        super().__init__(max_retries=retry)
        self.timeout = timeout

    def send(  # type: ignore[override]
        self, request: requests.PreparedRequest, **kwargs: Any
    ) -> requests.Response:
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = self.timeout
        return super().send(request, **kwargs)


def prepare(session: S, *, timeout: float = TIMEOUT, retries: int = RETRIES) -> S:
    """``session`` with the time limit, the retries and ePiframe's User-Agent."""
    adapter = _Adapter(timeout, retries)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers["User-Agent"] = USER_AGENT
    without_secrets(logging.getLogger("urllib3.connectionpool"))  # its addresses
    return session


def new_session(
    *, timeout: float = TIMEOUT, retries: int = RETRIES
) -> requests.Session:
    return prepare(requests.Session(), timeout=timeout, retries=retries)


@dataclass(frozen=True)
class Request:
    """A ``GET`` of JSON: the address and its parameters, headers and secrets
    (hidden in the errors, e.g. an API key in the parameters); ``timeout`` in
    seconds (also for sessions with their own, e.g. google-auth's 120 s)."""

    url: str
    params: Mapping[str, str] | None = None
    headers: Mapping[str, str] | None = None
    secrets: tuple[str, ...] = ()
    timeout: float = TIMEOUT

    def hidden(self, text: str) -> str:
        """``text`` without the secrets (also the values of the parameters
        named like secrets: they may be in an error of ``requests``)."""
        params = (self.params or {}).items()
        found = [value for name, value in params if name.lower() in SECRET_NAMES]
        return redact(text, [*self.secrets, *found])


NOT_MODIFIED = object()  # the answer 304 to the ETag sent


def get_json(
    session: requests.Session, request: Request, etag: str = ""
) -> tuple[Any, str]:
    """The JSON of ``request`` (:data:`NOT_MODIFIED` for the answer 304 to
    ``etag``) and its ETag; raises :class:`NetworkError`."""
    response = _get(session, request, {"If-None-Match": etag} if etag else {})
    if etag and response.status_code == requests.codes.not_modified:
        return NOT_MODIFIED, etag
    return _json(response, request), response.headers.get("ETag", "")


def _get(
    session: requests.Session, request: Request, extra: dict[str, str]
) -> requests.Response:
    """The answer to ``request`` with the ``extra`` headers."""
    try:
        return session.get(
            request.url,
            params=request.params,
            headers={**(request.headers or {}), **extra},
            timeout=request.timeout,
        )
    except requests.RequestException as error:
        raise NetworkError(request.hidden(f"No connection: {error}")) from error


def _json(response: requests.Response, request: Request) -> Any:
    """The JSON of an answer; raises :class:`NetworkError`."""
    if not response.ok:
        text = response.text[:LONGEST_TEXT]
        message = f"{request.url} answered {response.status_code}: {text}"
        raise HttpError(response.status_code, request.hidden(message))
    try:
        return response.json()
    except ValueError as error:
        raise NetworkError(request.hidden(f"Not JSON from {request.url}")) from error


@dataclass(frozen=True)
class Cached:
    """Data kept with the time they were fetched (or found unchanged)."""

    data: Any
    fetched: datetime
    etag: str = ""


class DataCache:
    """The last data of a plugin in the JSON file ``path`` (in its folder)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def read(self) -> Cached | None:
        """The kept data, ``None``: none (or a damaged file)."""
        try:
            content = json.loads(self.path.read_text(encoding="utf-8"))
            fetched = datetime.fromisoformat(content["fetched"])
            return Cached(content["data"], fetched, str(content.get("etag", "")))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self, data: Any, fetched: datetime, etag: str = "") -> None:
        content = {"fetched": fetched.isoformat(), "etag": etag, "data": data}
        write_text_atomic(self.path, json.dumps(content, ensure_ascii=False))


@dataclass(frozen=True)
class Fetched:
    """The data and when they were fetched; ``error``: why they are the kept
    ones (no connection, an error of the server)."""

    data: Any
    fetched: datetime
    error: NetworkError | None = None


def _now() -> datetime:
    return datetime.now().astimezone()


def fetch_json(
    session: requests.Session, request: Request, cache: DataCache
) -> Fetched:
    """The JSON of ``request``, kept in ``cache``; when it can't be fetched the
    kept data with the error (raises :class:`NetworkError` without them)."""
    cached = cache.read()
    if cached is None:
        data, etag = get_json(session, request)
    else:
        try:
            data, etag = get_json(session, request, cached.etag)
        except NetworkError as error:
            return Fetched(cached.data, cached.fetched, error)
        if data is NOT_MODIFIED:
            data = cached.data
    now = _now()
    cache.save(data, now, etag)
    return Fetched(data, now)
