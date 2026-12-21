"""The notifications as webhooks: a ``POST`` with JSON to ``webhook_url``.

Each notification is a request of its own (:func:`body`). With ``webhook_secret``
the header :data:`SIGNATURE` has the HMAC-SHA256 of the body with that secret (as
the webhooks of GitHub), so the receiver can check that it comes from the frame.

An answer 2xx means received. A notification that was refused (4xx) is dropped;
after other errors (the network, 5xx, 408, 429) it is sent again with the next
ones, with the same ``id``. The address is never logged: it often is a secret.
"""

import hashlib
import hmac
import json
from collections.abc import Callable, Mapping, Sequence
from http import HTTPStatus
from typing import Protocol

import requests

from epiframe.core.logs import get_logger
from epiframe.notify.message import Message
from epiframe.version import VERSION

SIGNATURE = "X-ePiframe-Signature"
EVENT = "X-ePiframe-Event"
TIMEOUT = 10  # seconds
MAX_WAITING = 100  # notifications kept while the receiver can't be reached
TRY_AGAIN = (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS)

log = get_logger("notify")

Post = Callable[[str, bytes, Mapping[str, str]], int]  # (url, body, headers) -> status


class Frame(Protocol):
    @property
    def webhook_url(self) -> str: ...

    @property
    def webhook_secret(self) -> str: ...


def post(url: str, data: bytes, headers: Mapping[str, str]) -> int:
    """The status of the answer (its body isn't read, a redirect not followed)."""
    with requests.post(
        url,
        data=data,
        headers=dict(headers),
        timeout=TIMEOUT,
        allow_redirects=False,
        stream=True,
    ) as response:
        return response.status_code


def body(message: Message, host: str) -> bytes:
    return json.dumps(
        {
            "id": message.id,
            "event": message.event,
            "state": message.state,
            "message": message.text,
            "detail": message.detail,
            "frame": host,
            "time": message.time.isoformat(timespec="seconds"),
            "version": VERSION,
        }
    ).encode()


def signature(secret: str, data: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()


def headers(message: Message, secret: str, data: bytes) -> dict[str, str]:
    values = {
        "Content-Type": "application/json",
        "User-Agent": f"ePiframe/{VERSION}",
        EVENT: message.event,
    }
    return values | ({SIGNATURE: signature(secret, data)} if secret else {})


def problem_of(status: int) -> str:
    """What is wrong with the answer, empty for a good one."""
    return "" if HTTPStatus(200) <= status < HTTPStatus(300) else f"HTTP {status}"


class WebhookChannel:
    def __init__(self, frame: Frame, host: str, send: Post = post) -> None:
        self.frame = frame
        self.host = host
        self.send = send
        self.waiting: list[Message] = []
        self.failing = False  # logged once, until it works again

    @property
    def enabled(self) -> bool:
        return bool(self.frame.webhook_url)

    def clear(self) -> None:
        self.waiting.clear()

    def deliver(self, messages: Sequence[Message], title: str) -> None:
        """Send ``messages`` (``title`` is for people) and those still waiting,
        the oldest first, until one has to be sent again later."""
        self.waiting = [*self.waiting, *messages][-MAX_WAITING:]
        while self.waiting and self._done(self.waiting[0]):
            self.waiting.pop(0)

    def try_once(self, message: Message) -> tuple[int | None, str]:
        """The status of the answer (``None``: no answer) and what is wrong."""
        data = body(message, self.host)
        values = headers(message, self.frame.webhook_secret, data)
        try:
            status = self.send(self.frame.webhook_url, data, values)
        except (requests.RequestException, ValueError) as error:
            # the text of the error has the address
            return None, f"no connection ({type(error).__name__})"
        return status, problem_of(status)

    def _done(self, message: Message) -> bool:
        """Send ``message``; ``False``: it has to be sent again."""
        status, problem = self.try_once(message)
        if not problem:
            self.failing = False
            return True
        if status is None or status >= 500 or status in TRY_AGAIN:
            self._log_failure(problem)
            return False
        log.error("Webhook %s refused: %s", message.event, problem)
        return True

    def _log_failure(self, problem: str) -> None:
        if not self.failing:
            log.warning("Webhook not sent yet: %s", problem)
        self.failing = True
