import hashlib
import hmac
import json
import logging
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from epiframe.notify import webhook
from epiframe.notify.console import NO_ADDRESS, WebhookTest
from epiframe.notify.message import Message, State
from epiframe.notify.webhook import EVENT, SIGNATURE, WebhookChannel
from epiframe.version import VERSION

URL = "http://ha.local/api/webhook/private-id"
NOON = datetime(2026, 12, 20, 12).astimezone()


@dataclass
class Frame:
    webhook_url: str = URL
    webhook_secret: str = ""


@dataclass
class Receiver:
    """Answers with ``answers`` in turn (an exception is raised), then 200."""

    answers: list[int | Exception] = field(default_factory=list)
    got: list[tuple[str, bytes, dict[str, str]]] = field(default_factory=list)

    def __call__(self, url: str, data: bytes, headers: Mapping[str, str]) -> int:
        self.got.append((url, data, dict(headers)))
        answer = self.answers.pop(0) if self.answers else 200
        if isinstance(answer, Exception):
            raise answer
        return answer

    def names(self) -> list[str]:
        return [json.loads(data)["event"] for _, data, _ in self.got]


@pytest.fixture(autouse=True)
def warnings(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="epiframe")


def message(event: str = "disk") -> Message:
    return Message(event, State.PROBLEM, "the disk is full", NOON, "0.1 GiB")


def test_request() -> None:
    receiver = Receiver()
    sent = message()
    WebhookChannel(Frame(), "frame", receiver).deliver([sent], "title")

    url, data, headers = receiver.got[0]
    assert url == URL
    assert json.loads(data) == {
        "id": sent.id,
        "event": "disk",
        "state": "problem",
        "message": "the disk is full",
        "detail": "0.1 GiB",
        "frame": "frame",
        "time": NOON.isoformat(),
        "version": VERSION,
    }
    assert headers["Content-Type"] == "application/json"
    assert headers[EVENT] == "disk"
    assert SIGNATURE not in headers


def test_signature() -> None:
    receiver = Receiver()
    frame = Frame(webhook_secret="s3cret")  # noqa: S106 (fake)
    WebhookChannel(frame, "frame", receiver).deliver([message()], "")

    _, data, headers = receiver.got[0]
    expected = hmac.new(b"s3cret", data, hashlib.sha256).hexdigest()
    assert headers[SIGNATURE] == f"sha256={expected}"


@pytest.mark.parametrize(
    "answer", [requests.ConnectionError(f"no route to {URL}"), 500, 429, 408]
)
def test_sent_again(answer: int | Exception, caplog: pytest.LogCaptureFixture) -> None:
    receiver = Receiver([answer, answer, 204])
    channel = WebhookChannel(Frame(), "frame", receiver)

    channel.deliver([message("a"), message("b")], "")
    channel.deliver([], "")
    channel.deliver([message("c")], "")

    assert receiver.names() == ["a", "a", "a", "b", "c"]  # in order
    assert receiver.got[0][1] == receiver.got[2][1]  # with the same id
    assert len(caplog.messages) == 1
    assert "private-id" not in caplog.text


@pytest.mark.parametrize("answer", [404, 302])
def test_refused_is_dropped(answer: int, caplog: pytest.LogCaptureFixture) -> None:
    receiver = Receiver([answer])
    channel = WebhookChannel(Frame(), "frame", receiver)

    channel.deliver([message("a"), message("b")], "")

    assert receiver.names() == ["a", "b"]
    assert channel.waiting == []
    assert f"Webhook a refused: HTTP {answer}" in caplog.text


def test_only_the_newest_wait() -> None:
    channel = WebhookChannel(Frame(), "frame", Receiver([500]))
    count = webhook.MAX_WAITING + 5
    channel.deliver([message(str(number)) for number in range(count)], "")
    assert channel.waiting[0].event == "5"
    channel.clear()
    assert channel.waiting == []


# --------------------------------------------------------------- a real request


class Handler(BaseHTTPRequestHandler):
    seen: list[tuple[str, bytes]]

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        self.seen.append((self.headers[EVENT], self.rfile.read(length)))
        self.send_response(302 if self.path == "/moved" else 200)
        self.send_header("Location", "/")
        self.end_headers()

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[HTTPServer]:
    Handler.seen = []
    with HTTPServer(("127.0.0.1", 0), Handler) as http:
        thread = threading.Thread(target=http.serve_forever)
        thread.start()
        yield http
        http.shutdown()
        thread.join()


class Config(dict[str, str]):
    def get(self, name: str) -> str:  # type: ignore[override]
        return self[name]

    def getint(self, name: str) -> int:
        return int(self[name])


def console(url: str, secret: str = "") -> tuple[int, list[str]]:
    said: list[str] = []
    config = Config(webhook_url=url, webhook_secret=secret)
    return WebhookTest(config, said.append).run(), said


def test_console(server: HTTPServer) -> None:
    address = f"http://127.0.0.1:{server.server_port}"

    assert console(address) == (0, ["Received (not signed, no webhook_secret)."])
    assert console(address, "x") == (0, ["Received (signed)."])
    assert console(f"{address}/moved") == (1, ["Not received: HTTP 302"])
    assert [event for event, _ in Handler.seen] == ["test"] * 3


def test_console_without_the_receiver() -> None:
    assert console("") == (1, [NO_ADDRESS])
    code, said = console("http://127.0.0.1:1/private-id")
    assert (code, said) == (1, ["Not received: no connection (ConnectionError)"])
