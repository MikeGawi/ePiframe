"""The test of the webhook (``epiframe test-webhook``)."""

import socket
from datetime import datetime

from epiframe.config.property import ValueSource
from epiframe.core.console import Say
from epiframe.notify.message import Message, State
from epiframe.notify.webhook import Post, WebhookChannel, post

NO_ADDRESS = (
    "Set webhook_url in the [Notifications] section of the configuration first."
)


class WebhookTest:
    """Sends a notification of the event ``test`` and shows the answer."""

    def __init__(
        self, config: ValueSource, say: Say = print, send: Post = post
    ) -> None:
        self.config = config
        self.say = say
        self.send = send

    @property
    def webhook_url(self) -> str:
        return self.config.get("webhook_url")

    @property
    def webhook_secret(self) -> str:
        return self.config.get("webhook_secret")

    def run(self) -> int:
        if not self.webhook_url:
            self.say(NO_ADDRESS)
            return 1
        channel = WebhookChannel(self, socket.gethostname(), self.send)
        now = datetime.now().astimezone()
        _, problem = channel.try_once(
            Message("test", State.INFO, "a test of the webhook", now)
        )
        signed = "signed" if self.webhook_secret else "not signed, no webhook_secret"
        self.say(f"Not received: {problem}" if problem else f"Received ({signed}).")
        return 1 if problem else 0
