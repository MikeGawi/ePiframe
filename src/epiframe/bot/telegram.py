"""Telegram bot (pyTelegramBotAPI): moves messages between Telegram and the commands.

Only the chats listed in ``chat_id`` control the frame. With an empty list nobody
does: the bot answers every chat with its id, so the owner knows what to add.

Buttons under a message (inline keyboards) need no setup at BotFather: a press
comes as a callback query over the same long polling; it is answered with a
short popup in the chat (``answerCallbackQuery``).
"""

from collections.abc import Iterable, Sequence
from contextlib import suppress
from pathlib import Path

import telebot
from telebot.types import (
    BotCommand,
    CallbackQuery,
    Chat,
    Document,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from epiframe.bot.commands import (
    ERROR_REP,
    NOT_ALLOWED_REP,
    UNSUPPORTED_REP,
    Button,
    Commands,
    Frame,
)
from epiframe.core.audit import audit
from epiframe.core.logs import get_logger
from epiframe.core.media_types import EXTENSIONS, MIME_PREFIX, TYPE_TO_EXTENSION
from epiframe.core.network import check_internet
from epiframe.service.temporary_commands import is_time
from epiframe.service.upload_commands import upload_answer
from epiframe.uploads.queue import Options, options_of

API_URL = "https://api.telegram.org"
CONNECTION_TIMEOUT = 5
# seconds a getUpdates request waits for messages (Telegram's long polling): the
# bot stops only after the running request, so it must be well below the time
# the service waits for its threads when stopping (10 s); the library's default
# of 20 s left the bot running at every stop
POLL_TIMEOUT = 5
MARKDOWN = "Markdown"
UPLOAD_PHOTO_ACTION = "upload_photo"
PHOTO_EXTENSION = "jpg"  # Telegram sends compressed photos as JPEG
HIDDEN = "<token>"
NOT_ALLOWED_PRESS = "This chat is not allowed to control the frame"
POPUP_LIMIT = 200  # characters of a button press answer
CAPTION_LIMIT = 1024  # characters of the caption of a photo (Telegram)
ALBUMS = 50  # the albums whose caption the bot remembers

log = get_logger("telegram")


def hide_token(text: str, token: str) -> str:
    """Remove the token from ``text`` (request URLs contain it: ``/bot<token>/``)."""
    return text.replace(token, HIDDEN) if token else text


def connect(
    token: str, timeout: float = CONNECTION_TIMEOUT, *, threaded: bool = False
) -> telebot.TeleBot:
    """Return a bot for ``token`` that Telegram accepted.

    ``threaded``: the bot gets a pool of worker threads for its handlers, only
    for the bot that polls (pyTelegramBotAPI starts the pool with the bot and
    never ends it: a bot made for a check or one message would leave two
    threads behind every time).

    A malformed token raises ``ValueError``; no connection or a token refused by
    Telegram raise ``Warning`` (a configuration warning, the network may be down).
    The messages never contain the token.
    """
    bot = telebot.TeleBot(token, threaded=threaded)
    error = check_internet(API_URL, timeout)
    if error:
        raise Warning(error)
    try:
        bot.get_me()
    except Exception as exception:
        raise Warning(hide_token(str(exception), token)) from None
    return bot


def check_token(token: str) -> None:
    """Configuration check of the ``token`` entry."""
    connect(token)


def allowed_chats(value: str) -> set[int]:
    """The ``chat_id`` entry (comma separated ids) as a set."""
    return {int(item) for item in value.split(",") if item.strip()}


def document_extension(document: Document) -> str | None:
    """Extension for an image sent as a file, ``None`` for other files."""
    mime_type = document.mime_type or ""
    if not mime_type.startswith(MIME_PREFIX):
        return None
    extension = TYPE_TO_EXTENSION.get(mime_type) or _name_extension(document.file_name)
    return extension if extension in EXTENSIONS else None


def _name_extension(name: str | None) -> str:
    return Path(name or "").suffix[1:].lower()


def chat_name(chat: Chat) -> str:
    """The name of the chat: the title of a group, else the person's user name
    or first name."""
    return chat.title or chat.username or chat.first_name or ""


def every_press(_press: CallbackQuery) -> bool:
    """The filter of the button press handler: every press."""
    return True


def keyboard(buttons: Sequence[Button]) -> InlineKeyboardMarkup | None:
    """``buttons`` in one row under a message (``None`` without buttons)."""
    if not buttons:
        return None
    markup = InlineKeyboardMarkup()
    markup.row(*(InlineKeyboardButton(b.text, callback_data=b.data) for b in buttons))
    return markup


def attachment(message: Message) -> tuple[str, str] | None:
    """``(file id, extension)`` of the photo in ``message``, ``None`` without one.

    A photo comes in several sizes (the biggest is the last one); an image sent as
    a file (document) keeps its original quality.
    """
    if message.photo:
        return message.photo[-1].file_id, PHOTO_EXTENSION
    if message.document and (extension := document_extension(message.document)):
        return message.document.file_id, extension
    return None


class TelegramChat:
    """:class:`epiframe.bot.commands.Chat` of one Telegram chat."""

    def __init__(self, bot: telebot.TeleBot, chat_id: int, name: str = "") -> None:
        self.bot = bot
        self.chat_id = chat_id
        self.name = name  # the user name or the title of the chat

    @property
    def who(self) -> str:
        """``Telegram chat 12345 (Bob)`` (see :mod:`epiframe.core.audit`)."""
        name = f" ({self.name})" if self.name else ""
        return f"Telegram chat {self.chat_id}{name}"

    def send_text(self, text: str, markdown: bool = False) -> None:
        # no parse mode by default: "_" or "*" in an echo or a path would break it
        self.bot.send_message(
            self.chat_id, text, parse_mode=MARKDOWN if markdown else ""
        )

    def send_photo(
        self, path: Path, buttons: Sequence[Button] = (), caption: str = ""
    ) -> None:
        self.bot.send_chat_action(self.chat_id, UPLOAD_PHOTO_ACTION)
        with path.open("rb") as photo:
            self.bot.send_photo(
                self.chat_id,
                photo,
                caption=caption[:CAPTION_LIMIT] or None,
                reply_markup=keyboard(buttons),
            )

    def send_image(self, data: bytes, caption: str) -> None:
        self.bot.send_chat_action(self.chat_id, UPLOAD_PHOTO_ACTION)
        self.bot.send_photo(self.chat_id, data, caption=caption)


class TelegramBot:
    """The bot of the frame; :meth:`start` blocks while it polls Telegram."""

    def __init__(self, frame: Frame, bot: telebot.TeleBot | None = None) -> None:
        frame.refresh()
        self.frame = frame
        self.token = frame.token
        self.bot = bot or connect(self.token, threaded=True)
        self.commands = Commands(frame)
        # the options of the albums (a Telegram album: one message a photo, the
        # caption in one of them): for all its photos; answered once
        self.albums: dict[str, Options] = {}
        self.bot.set_update_listener(self.handle)
        self.bot.register_callback_query_handler(self.handle_press, func=every_press)
        if not allowed_chats(frame.chat_id):
            log.warning(
                "Telegram bot: chat_id is empty, nobody can control the frame "
                "(the bot answers with the chat id to add)"
            )

    def start(self) -> None:
        self.register_commands()
        self.bot.infinity_polling(
            timeout=CONNECTION_TIMEOUT, long_polling_timeout=POLL_TIMEOUT
        )

    def stop(self) -> None:
        self.bot.stop_polling()  # type: ignore[no-untyped-call]

    def register_commands(self) -> None:
        """Show the commands in the Telegram menu (no BotFather setup needed)."""
        commands = [
            BotCommand(command.name, command.description)
            for command in self.commands.menu()
        ]
        try:
            self.bot.set_my_commands(commands)
        except Exception as exception:
            log.warning(
                "Telegram bot: can't register the commands: %s",
                hide_token(str(exception), self.token),
            )

    def handle(self, messages: Iterable[Message]) -> None:
        self.frame.refresh()
        for message in messages:
            self.handle_message(message)

    def handle_message(self, message: Message) -> None:
        chat = TelegramChat(self.bot, message.chat.id, chat_name(message.chat))
        try:
            self.dispatch(message, chat)
        except Exception as exception:
            log.error("Telegram bot error: %s", hide_token(str(exception), self.token))
            with suppress(Exception):
                chat.send_text(ERROR_REP)

    def handle_press(self, press: CallbackQuery) -> None:
        """A pressed button: run its command for the chat of the message."""
        self.frame.refresh()
        try:
            answer = self.press_answer(press)
        except Exception as exception:
            log.error("Telegram bot error: %s", hide_token(str(exception), self.token))
            answer = ERROR_REP
        with suppress(Exception):
            self.bot.answer_callback_query(press.id, answer[:POPUP_LIMIT] or None)

    def press_answer(self, press: CallbackQuery) -> str:
        message = press.message
        if message is None:  # only for inline mode, not used by the bot
            raise ValueError("The pressed button has no message")
        chat = TelegramChat(self.bot, message.chat.id, chat_name(message.chat))
        if chat.chat_id not in allowed_chats(self.frame.chat_id):
            log.warning(
                "Telegram bot: button pressed in a not allowed chat %s", chat.chat_id
            )
            return NOT_ALLOWED_PRESS
        return self.commands.press(press.data or "", chat)

    def dispatch(self, message: Message, chat: TelegramChat) -> None:
        allowed = allowed_chats(self.frame.chat_id)
        if chat.chat_id not in allowed:
            self.refuse(chat, bool(allowed))
        elif message.content_type == "text":
            self.commands.run(message.text or "", chat)
        elif found := attachment(message):
            self.upload_photo(message, *found, chat)
        else:
            chat.send_text(UNSUPPORTED_REP)

    @staticmethod
    def refuse(chat: TelegramChat, whitelist: bool) -> None:
        log.warning("Telegram bot: message from a not allowed chat %s", chat.chat_id)
        if not whitelist:
            chat.send_text(NOT_ALLOWED_REP.format(chat.chat_id))

    def upload_photo(
        self, message: Message, file_id: str, extension: str, chat: TelegramChat
    ) -> None:
        """Put the photo into the queue of the uploads (shown now when nothing
        waits); its caption: the time, ``keep``, the caption of the photo."""
        info = self.bot.get_file(file_id)
        if not info.file_path:
            raise ValueError("Telegram gave no file to download")
        content = self.bot.download_file(info.file_path)
        group = message.media_group_id or ""
        known = group in self.albums
        options = self.options(message.caption or "", group)
        added = self.frame.upload(
            content, extension, options, sender=chat.name, group=group
        )
        audit(chat.who, "photo uploaded")
        if not known:  # an album: one answer
            chat.send_text(upload_answer(self.frame, added, options))

    def options(self, caption: str, group: str) -> Options:
        """The options of the caption; of an album: of the caption of any of
        its photos (also for those that wait already)."""
        if not group:
            return options_of(caption, is_time)
        if caption:
            self.albums[group] = options_of(caption, is_time)
            self.frame.uploads.apply(group, self.albums[group])
        elif group not in self.albums:
            self.albums[group] = Options()
        while len(self.albums) > ALBUMS:
            del self.albums[next(iter(self.albums))]
        return self.albums.get(group, Options())
