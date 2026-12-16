import logging
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
import requests_mock as requests_mock_module
from requests.adapters import HTTPAdapter

from epiframe.plugins import network
from epiframe.plugins.network import (
    HIDDEN,
    NOT_MODIFIED,
    RETRY_STATUS,
    USER_AGENT,
    Cached,
    DataCache,
    HttpError,
    NetworkError,
    Request,
    SecretFilter,
    fetch_json,
    get_json,
    new_session,
    prepare,
    redact,
    without_secrets,
)

URL = "https://api.example.com/data"
NOON = datetime(2026, 12, 15, 12, 0).astimezone()


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("GET /x?key=abc123&q=1", f"GET /x?key={HIDDEN}&q=1"),
        ("https://a/b?q=1&APPID=xyz#top", f"https://a/b?q=1&APPID={HIDDEN}#top"),
        ("/cb?code=AQB-1&state=s", f"/cb?code={HIDDEN}&state=s"),
        ("Authorization: Bearer ya29.a0-Af_b=", f"Authorization: Bearer {HIDDEN}"),
        ("https://user:pass@host/x", f"https://{HIDDEN}@host/x"),
        ("?monkey=1&keys=2", "?monkey=1&keys=2"),  # other names
    ],
)
def test_redact(text: str, hidden: str) -> None:
    assert redact(text) == hidden


def test_redact_given_secrets() -> None:
    assert redact("token abcdef and ab", ["abcdef", "ab"]) == f"token {HIDDEN} and ab"


def test_secret_filter(caplog: pytest.LogCaptureFixture) -> None:
    logger = without_secrets(logging.getLogger("test.network"))
    without_secrets(logger)  # once

    logger.warning("Calling %s", "https://a/b?api_key=123")
    logger.warning("Plain %s", "text")

    assert sum(isinstance(item, SecretFilter) for item in logger.filters) == 1
    assert caplog.messages == [f"Calling https://a/b?api_key={HIDDEN}", "Plain text"]
    assert caplog.records[1].args == ("text",)


def test_prepare() -> None:
    session = prepare(requests.Session(), timeout=5, retries=1)
    adapter = session.get_adapter(URL)

    assert isinstance(adapter, network._Adapter)
    assert adapter.timeout == 5
    assert adapter.max_retries.total == 1
    assert adapter.max_retries.status_forcelist == RETRY_STATUS
    assert adapter.max_retries.respect_retry_after_header is False
    assert session.get_adapter("http://x") is adapter
    assert session.headers["User-Agent"] == USER_AGENT


def test_new_session() -> None:
    adapter = new_session().get_adapter(URL)

    assert isinstance(adapter, network._Adapter)
    assert (adapter.timeout, adapter.max_retries.total) == (30, 2)


@pytest.mark.parametrize(("given", "used"), [(None, 30), (3, 3)])
def test_adapter_timeout(given: float | None, used: float) -> None:
    adapter = network._Adapter(30, 2)
    request = requests.Request("GET", URL).prepare()

    with patch.object(HTTPAdapter, "send") as send:
        adapter.send(request, timeout=given)

    assert send.call_args.kwargs["timeout"] == used


@pytest.fixture
def session() -> requests.Session:
    return requests.Session()


def test_get_json(
    session: requests.Session, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, json={"a": 1}, headers={"ETag": '"v1"'})

    data = get_json(session, Request(URL, {"q": "x"}, {"Accept": "json"}))

    assert data == ({"a": 1}, '"v1"')
    assert requests_mock.request_history[-1].qs == {"q": ["x"]}
    assert requests_mock.request_history[-1].headers["Accept"] == "json"
    assert requests_mock.request_history[-1].timeout == 30
    assert "If-None-Match" not in requests_mock.request_history[-1].headers


def test_get_json_not_modified(
    session: requests.Session, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, status_code=304)

    assert get_json(session, Request(URL), etag='"v1"') == (NOT_MODIFIED, '"v1"')
    assert requests_mock.request_history[-1].headers["If-None-Match"] == '"v1"'


def test_get_json_http_error(
    session: requests.Session, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, status_code=403, text="Bad key secret123 " + "x" * 300)
    request = Request(URL, {"appid": "secret123"})

    with pytest.raises(HttpError) as raised:
        get_json(session, request)

    assert raised.value.status == 403
    message = str(raised.value)
    assert message.startswith(f"{URL} answered 403: Bad key {HIDDEN} xxx")
    assert len(message) < 260


def test_get_json_without_connection(
    session: requests.Session, requests_mock: requests_mock_module.Mocker
) -> None:
    error = requests.ConnectionError("Max retries with url: /data?token=tok-123")
    requests_mock.get(URL, exc=error)

    with pytest.raises(NetworkError, match="No connection") as raised:
        get_json(session, Request(URL, secrets=("tok-123",)))

    assert "tok-123" not in str(raised.value)


def test_get_json_not_json(
    session: requests.Session, requests_mock: requests_mock_module.Mocker
) -> None:
    requests_mock.get(URL, text="<html>")

    with pytest.raises(NetworkError, match=f"Not JSON from {URL}"):
        get_json(session, Request(URL))


@pytest.fixture
def cache(tmp_path: Path) -> DataCache:
    return DataCache(tmp_path / "data.json")


def test_cache(cache: DataCache) -> None:
    assert cache.read() is None

    cache.save({"ł": [1]}, NOON, '"v1"')

    assert cache.read() == Cached({"ł": [1]}, NOON, '"v1"')
    assert "ł" in cache.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"fetched": "x", "data": 1}'])
def test_damaged_cache(cache: DataCache, text: str) -> None:
    cache.path.write_text(text)

    assert cache.read() is None


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network, "_now", lambda: NOON)


@pytest.mark.usefixtures("clock")
def test_fetch_json(
    session: requests.Session,
    cache: DataCache,
    requests_mock: requests_mock_module.Mocker,
) -> None:
    requests_mock.get(URL, json=[1], headers={"ETag": "e1"})

    fetched = fetch_json(session, Request(URL), cache)

    assert (fetched.data, fetched.fetched, fetched.error) == ([1], NOON, None)
    assert cache.read() == Cached([1], NOON, "e1")


@pytest.mark.usefixtures("clock")
def test_fetch_json_unchanged(
    session: requests.Session,
    cache: DataCache,
    requests_mock: requests_mock_module.Mocker,
) -> None:
    cache.save([1], datetime(2026, 12, 14).astimezone(), "e1")
    requests_mock.get(URL, status_code=304)

    fetched = fetch_json(session, Request(URL), cache)

    assert (fetched.data, fetched.fetched) == ([1], NOON)
    assert cache.read() == Cached([1], NOON, "e1")


def test_fetch_json_offline(
    session: requests.Session,
    cache: DataCache,
    requests_mock: requests_mock_module.Mocker,
) -> None:
    yesterday = datetime(2026, 12, 14).astimezone()
    cache.save([1], yesterday)
    requests_mock.get(URL, status_code=503)

    fetched = fetch_json(session, Request(URL), cache)

    assert (fetched.data, fetched.fetched) == ([1], yesterday)
    assert isinstance(fetched.error, HttpError)
    assert fetched.error.status == 503


def test_fetch_json_offline_without_data(
    session: requests.Session,
    cache: DataCache,
    requests_mock: requests_mock_module.Mocker,
) -> None:
    requests_mock.get(URL, exc=requests.ConnectTimeout("slow"))

    with pytest.raises(NetworkError, match="No connection: slow"):
        fetch_json(session, Request(URL), cache)


def test_now_has_a_time_zone() -> None:
    assert network._now().tzinfo is not None


@pytest.mark.usefixtures("clock")
def test_fetch_json_changed(
    session: requests.Session,
    cache: DataCache,
    requests_mock: requests_mock_module.Mocker,
) -> None:
    cache.save([1], datetime(2026, 12, 14).astimezone(), "e1")
    requests_mock.get(URL, json=[2], headers={"ETag": "e2"})

    fetched = fetch_json(session, Request(URL), cache)

    assert (fetched.data, fetched.fetched) == ([2], NOON)
    assert cache.read() == Cached([2], NOON, "e2")
