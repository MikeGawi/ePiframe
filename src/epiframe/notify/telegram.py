"""The notifications as Telegram messages to the ``notify_chat_id`` chats.

They need the bot's ``token`` and ``notify_chat_id``, not the running bot
(``use_telebot``): they are only sent, nothing is read.
"""

from collections.abc import Callable, Sequence
from enum import Enum
from typing import Protocol

import telebot
from telebot.apihelper import ApiTelegramException

from epiframe.bot.telegram import allowed_chats, hide_token
from epiframe.core.logs import get_logger
from epiframe.notify.message import PHOTO_SHOWN, Message

MAX_WAITING = 50  # lines kept while Telegram can't be reached (the newest)

log = get_logger("notify")

Send = Callable[[str, int, str], None]  # (token, chat id, text)


class Frame(Protocol):
    @property
    def token(self) -> str: ...

    @property
    def notify_chat_id(self) -> str: ...


def send_message(token: str, chat_id: int, text: str) -> None:
    # no worker threads: they would stay behind after every message
    telebot.TeleBot(token, threaded=False).send_message(chat_id, text)


class Delivery(Enum):
    SENT = "sent"
    REFUSED = "refused"
    RETRY = "retry"


class TelegramChannel:
    def __init__(self, frame: Frame, send: Send = send_message) -> None:
        self.frame = frame
        self.send = send
        self.waiting: list[str] = []

    @property
    def enabled(self) -> bool:
        return bool(self.frame.token and allowed_chats(self.frame.notify_chat_id))

    def clear(self) -> None:
        self.waiting.clear()

    def deliver(self, messages: Sequence[Message], title: str) -> None:
        """Send ``messages`` as one, below ``title``; when no chat got it because
        of the network, it waits for the next time."""
        self.waiting += [
            message.line() for message in messages if message.event != PHOTO_SHOWN
        ]
        self.waiting = self.waiting[-MAX_WAITING:]
        if self.waiting and self._sent("\n".join([title, *self.waiting])):
            self.waiting = []

    def _sent(self, text: str) -> bool:
        chats = sorted(allowed_chats(self.frame.notify_chat_id))
        results = [self._send_to(chat, text) for chat in chats]
        return Delivery.RETRY not in results or Delivery.SENT in results

    def _send_to(self, chat: int, text: str) -> Delivery:
        """Send ``text`` to ``chat``. Telegram's refusals (a wrong chat id, a
        removed bot) are only logged; other errors (the network) are retried."""
        token = self.frame.token
        try:
            self.send(token, chat, text)
        except ApiTelegramException as error:
            message = hide_token(str(error), token)
            log.error("Telegram notification to chat %s refused: %s", chat, message)
            return Delivery.REFUSED
        except Exception as error:
            message = hide_token(str(error), token)
            log.warning("Telegram notification not sent yet: %s", message)
            return Delivery.RETRY
        return Delivery.SENT
