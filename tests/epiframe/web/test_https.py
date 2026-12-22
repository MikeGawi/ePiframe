import socket
import ssl
import threading
import urllib.request
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from werkzeug.serving import BaseWSGIServer
from werkzeug.test import Client

from epiframe.config import paths
from epiframe.web.app import WebUI
from epiframe.web.https import TlsServer, https_url, redirect_app
from tests.epiframe.web.conftest import MakeWeb


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.mark.parametrize(
    ("host", "port", "path", "expected"),
    [
        ("frame.local", 443, "/tools?", "https://frame.local/tools"),
        ("frame.local:8080", 8443, "/a?b=1", "https://frame.local:8443/a?b=1"),
        ("[fe80::1]:80", 443, "/", "https://[fe80::1]/"),
        ("fe80::1", 443, "/", "https://fe80::1/"),  # no port: as given
    ],
)
def test_https_url(host: str, port: int, path: str, expected: str) -> None:
    assert https_url(host, port, path) == expected


def test_https_url_without_a_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("socket.gethostname", lambda: "frame")

    assert https_url("", 443, "/") == "https://frame/"


def test_redirect() -> None:
    client = Client(redirect_app(8443))

    answer = client.post("/api/action=next?argument=2", headers={"Host": "10.0.0.5"})

    # the method and the body stay; not kept: turning HTTPS off works at once
    assert answer.status_code == 307
    assert answer.headers["Cache-Control"] == "no-store"
    assert (
        answer.headers["Location"] == "https://10.0.0.5:8443/api/action=next?argument=2"
    )


@pytest.fixture
def https_web(make_web: MakeWeb) -> tuple[WebUI, int, int]:
    plain, secure = free_port(), free_port()
    web = make_web(
        use_web="1",
        web_host="127.0.0.1",
        web_port=str(plain),
        web_https="1",
        web_https_port=str(secure),
    )
    return web, plain, secure


@pytest.fixture
def serving(https_web: tuple[WebUI, int, int]) -> Iterator[tuple[int, int]]:
    web, plain, secure = https_web
    servers = web.servers()
    threads = [
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        for server in servers
    ]
    for thread in threads:
        thread.start()
    try:
        yield plain, secure
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


def test_secure_cookies(https_web: tuple[WebUI, int, int]) -> None:
    secure = https_web[0].app.config
    assert secure["SESSION_COOKIE_SECURE"]
    assert secure["REMEMBER_COOKIE_SECURE"]


def test_plain_cookies(web: WebUI) -> None:
    assert not web.app.config["SESSION_COOKIE_SECURE"]


def test_https_and_the_redirect(serving: tuple[int, int]) -> None:
    plain, secure = serving
    # the self-signed certificate is for 127.0.0.1: checked as a browser would
    tls = ssl.create_default_context(cafile=paths.WEB_CERTIFICATE_FILE)
    url = f"https://127.0.0.1:{secure}/api/get_status"

    with urllib.request.urlopen(url, context=tls, timeout=10) as answer:
        assert answer.status == 200

    with socket.create_connection(("127.0.0.1", plain), timeout=10) as connection:
        connection.sendall(b"GET /tools HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        head = connection.recv(4096).decode()
    assert head.startswith("HTTP/1.1 307")
    assert f"Location: https://127.0.0.1:{secure}/tools\r\n" in head


def test_handshake_of_a_silent_client(
    serving: tuple[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A client that never speaks TLS doesn't hold up the others."""
    _, secure = serving
    tls = ssl.create_default_context(cafile=paths.WEB_CERTIFICATE_FILE)
    with socket.create_connection(("127.0.0.1", secure), timeout=10):
        url = f"https://127.0.0.1:{secure}/api/get_status"
        with urllib.request.urlopen(url, context=tls, timeout=10) as answer:
            assert answer.status == 200


def test_failed_handshake_is_dropped() -> None:
    server = MagicMock()
    request = MagicMock()
    request.do_handshake.side_effect = ssl.SSLError("wrong version number")

    TlsServer.finish_request(server, request, ("10.0.0.9", 5000))

    request.settimeout.assert_called_once_with(15)
    server.RequestHandlerClass.assert_not_called()


def test_plain_servers(make_web: MakeWeb) -> None:
    web = make_web(use_web="1", web_host="127.0.0.1", web_port=str(free_port()))
    servers = web.servers()
    try:
        assert len(servers) == 1
        assert isinstance(servers[0], BaseWSGIServer)
        assert not isinstance(servers[0], TlsServer)
    finally:
        servers[0].server_close()
