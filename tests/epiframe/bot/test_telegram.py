import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call, create_autospec, patch

import pytest
import requests
import requests_mock
import telebot
from telebot.apihelper import ApiTelegramException
from telebot.types import BotCommand, CallbackQuery

from epiframe.bot import telegram
from epiframe.bot.commands import COMMANDS, Button, help_text
from epiframe.bot.telegram import (
    API_URL,
    CAPTION_LIMIT,
    CONNECTION_TIMEOUT,
    HIDDEN,
    POLL_TIMEOUT,
    TelegramBot,
    TelegramChat,
    allowed_chats,
    attachment,
    check_token,
    connect,
    hide_token,
    keyboard,
)
from epiframe.uploads.queue import Options
from tests.epiframe.bot.conftest import FakeFrame, message

TOKEN = "123456:SECRET-token"  # noqa: S105 (fake)
GET_ME = f"{API_URL}/bot{TOKEN}/getMe"
ME = {"ok": True, "result": {"id": 123456, "is_bot": True, "first_name": "ePiframe"}}


@pytest.fixture
def http() -> Iterator[requests_mock.Mocker]:
    with requests_mock.Mocker() as mocker:
        yield mocker


@pytest.fixture
def api() -> MagicMock:
    api: MagicMock = create_autospec(telebot.TeleBot, instance=True)
    return api


@pytest.fixture
def bot(frame: FakeFrame, api: MagicMock) -> TelegramBot:
    return TelegramBot(frame, api)


@pytest.fixture(autouse=True)
def info_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


def photo_sizes(*ids: str) -> list[dict[str, Any]]:
    return [
        {"file_id": file_id, "file_unique_id": file_id, "width": 1, "height": 1}
        for file_id in ids
    ]


def document(**fields: Any) -> dict[str, Any]:
    return {"file_id": "doc", "file_unique_id": "doc"} | fields


# ------------------------------------------------------------------ helpers


def test_hide_token() -> None:
    assert hide_token(f"url /bot{TOKEN}/getMe", TOKEN) == f"url /bot{HIDDEN}/getMe"
    assert hide_token("no token", TOKEN) == "no token"
    assert hide_token("empty token", "") == "empty token"


def test_allowed_chats() -> None:
    assert allowed_chats("1, -2,3") == {1, -2, 3}
    assert allowed_chats("") == set()
    assert allowed_chats("1,") == {1}


def test_attachment_photo() -> None:
    # the biggest size is the last one
    assert attachment(message(photo=photo_sizes("small", "big"))) == ("big", "jpg")


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"mime_type": "image/png", "file_name": "a.jpg"}, ("doc", "png")),
        ({"mime_type": "image/x-unknown", "file_name": "A.JPEG"}, ("doc", "jpeg")),
        ({"mime_type": "image/x-unknown", "file_name": "a.xyz"}, None),
        ({"mime_type": "image/x-unknown"}, None),
        ({"mime_type": "application/pdf", "file_name": "a.jpg"}, None),
        ({"file_name": "a.jpg"}, None),
    ],
)
def test_attachment_document(
    fields: dict[str, Any], expected: tuple[str, str] | None
) -> None:
    assert attachment(message(document=document(**fields))) == expected


def test_attachment_text() -> None:
    assert attachment(message(text="/ping")) is None


# ------------------------------------------------------------------ connect


def test_connect(http: requests_mock.Mocker) -> None:
    http.get(API_URL)
    http.get(GET_ME, json=ME)

    bot = connect(TOKEN)

    assert isinstance(bot, telebot.TeleBot)
    assert not bot.threaded  # no worker threads left behind


def test_connect_threaded(http: requests_mock.Mocker) -> None:
    http.get(API_URL)
    http.get(GET_ME, json=ME)

    bot = connect(TOKEN, threaded=True)

    assert bot.threaded
    bot.worker_pool.close()  # type: ignore[no-untyped-call]


def test_connect_malformed_token() -> None:
    with pytest.raises(ValueError, match="colon"):
        connect("no-colon")


def test_connect_no_internet(http: requests_mock.Mocker) -> None:
    http.get(API_URL, exc=requests.ConnectionError("no route to host"))

    with pytest.raises(Warning, match="no route to host"):
        connect(TOKEN)


def test_connect_refused_token(http: requests_mock.Mocker) -> None:
    http.get(API_URL)
    http.get(
        GET_ME,
        status_code=401,
        json={"ok": False, "error_code": 401, "description": "Unauthorized"},
    )

    with pytest.raises(Warning, match="Unauthorized"):
        connect(TOKEN)


def test_connect_hides_token(http: requests_mock.Mocker) -> None:
    # requests errors contain the URL, and the URL contains the token
    http.get(API_URL)
    http.get(GET_ME, exc=requests.ConnectionError(f"Max retries with url: {GET_ME}"))

    with pytest.raises(Warning) as warning:
        connect(TOKEN)

    assert TOKEN not in str(warning.value)
    assert HIDDEN in str(warning.value)


def test_check_token() -> None:
    with patch.object(telegram, "connect") as connect_mock:
        check_token(TOKEN)

    connect_mock.assert_called_once_with(TOKEN)


# ------------------------------------------------------------------ chat


def test_chat_send_text(api: MagicMock) -> None:
    chat = TelegramChat(api, 5)

    chat.send_text("snake_case")
    chat.send_text("*bold*", markdown=True)

    assert api.send_message.call_args_list == [
        call(5, "snake_case", parse_mode=""),
        call(5, "*bold*", parse_mode="Markdown"),
    ]


def test_chat_send_photo(api: MagicMock, tmp_path: Path) -> None:
    photo = tmp_path / "photo.bmp"
    photo.write_bytes(b"BM")
    sent: list[bytes] = []
    api.send_photo.side_effect = lambda _chat, file, **_: sent.append(file.read())

    TelegramChat(api, 5).send_photo(photo)

    api.send_chat_action.assert_called_once_with(5, "upload_photo")
    assert sent == [b"BM"]
    assert api.send_photo.call_args.kwargs["caption"] is None


def test_chat_send_photo_with_a_caption(api: MagicMock, tmp_path: Path) -> None:
    photo = tmp_path / "photo.bmp"
    photo.write_bytes(b"BM")

    TelegramChat(api, 5).send_photo(photo, caption="x" * 2000)

    assert api.send_photo.call_args.kwargs["caption"] == "x" * CAPTION_LIMIT


# ------------------------------------------------------------------ bot


def test_bot_init(frame: FakeFrame, api: MagicMock, bot: TelegramBot) -> None:
    assert frame.calls == [("refresh",)]
    assert bot.token == TOKEN
    api.set_update_listener.assert_called_once_with(bot.handle)


def test_bot_init_connects(frame: FakeFrame, api: MagicMock) -> None:
    with patch.object(telegram, "connect", return_value=api) as connect_mock:
        bot = TelegramBot(frame)

    connect_mock.assert_called_once_with(TOKEN, threaded=True)
    assert bot.bot is api


def test_bot_init_empty_chat_id(
    frame: FakeFrame, api: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    frame.chat_id = ""

    TelegramBot(frame, api)

    assert "chat_id is empty, nobody can control the frame" in caplog.text


def test_bot_init_no_warning(
    bot: TelegramBot, caplog: pytest.LogCaptureFixture
) -> None:
    assert caplog.text == ""


def test_start(api: MagicMock, bot: TelegramBot) -> None:
    bot.start()

    commands = api.set_my_commands.call_args.args[0]
    assert [(command.command, command.description) for command in commands] == [
        (command.name, command.description) for command in bot.commands.menu()
    ]
    assert len(commands) > len(COMMANDS)  # with the frame's commands
    assert all(isinstance(command, BotCommand) for command in commands)
    api.infinity_polling.assert_called_once_with(
        timeout=CONNECTION_TIMEOUT, long_polling_timeout=POLL_TIMEOUT
    )


def test_start_commands_not_registered(
    api: MagicMock, bot: TelegramBot, caplog: pytest.LogCaptureFixture
) -> None:
    api.set_my_commands.side_effect = requests.ConnectionError(f"url /bot{TOKEN}/")

    bot.start()

    assert f"can't register the commands: url /bot{HIDDEN}/" in caplog.text
    assert TOKEN not in caplog.text
    api.infinity_polling.assert_called_once_with(
        timeout=CONNECTION_TIMEOUT, long_polling_timeout=POLL_TIMEOUT
    )


def test_stop(api: MagicMock, bot: TelegramBot) -> None:
    bot.stop()

    api.stop_polling.assert_called_once_with()


def test_handle_refreshes_once(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot
) -> None:
    bot.handle([message(text="/ping"), message(text="/ping")])

    assert frame.calls == [("refresh",), ("refresh",)]
    assert api.send_message.call_args_list == [call(1, "Pong", parse_mode="")] * 2


def test_handle_command(api: MagicMock, bot: TelegramBot) -> None:
    bot.handle([message(chat_id=-2, text="/help@ePiframeBot")])

    api.send_message.assert_called_once_with(
        -2, help_text(bot.commands.menu()), parse_mode="Markdown"
    )


def test_handle_not_allowed_chat(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot, caplog: pytest.LogCaptureFixture
) -> None:
    bot.handle([message(chat_id=7, text="/reboot")])

    assert frame.calls == [("refresh",), ("refresh",)]
    api.send_message.assert_not_called()
    assert "message from a not allowed chat 7" in caplog.text


def test_handle_empty_whitelist(frame: FakeFrame, api: MagicMock) -> None:
    frame.chat_id = ""
    bot = TelegramBot(frame, api)

    bot.handle([message(chat_id=7, text="/reboot")])

    assert ("reboot",) not in frame.calls
    api.send_message.assert_called_once_with(
        7,
        "This chat is not allowed to control the frame.\n"
        "Add its id 7 to chat_id in the [Telegram bot] section of the configuration.",
        parse_mode="",
    )


def test_handle_unsupported_content(api: MagicMock, bot: TelegramBot) -> None:
    bot.handle([message(location={"latitude": 53.3, "longitude": 7.8})])

    api.send_message.assert_called_once_with(
        1, "Content type unsupported", parse_mode=""
    )


def uploads(frame: FakeFrame) -> list[tuple[Any, ...]]:
    return [call[1:] for call in frame.calls if call[0] == "upload"]


def test_handle_photo(frame: FakeFrame, api: MagicMock, bot: TelegramBot) -> None:
    api.get_file.return_value.file_path = "photos/file_1.jpg"
    api.download_file.return_value = b"JPEG"

    bot.handle([message(photo=photo_sizes("small", "big"))])

    api.get_file.assert_called_once_with("big")
    api.download_file.assert_called_once_with("photos/file_1.jpg")
    assert uploads(frame) == [(b"JPEG", "jpg", Options(), "", "")]
    api.send_message.assert_called_once_with(
        1, "Sending photo to display", parse_mode=""
    )


def test_handle_photos_one_after_another(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot
) -> None:
    api.get_file.return_value.file_path = "photos/file_1.jpg"
    api.download_file.return_value = b"JPEG"
    sender = {"id": 1, "type": "private", "first_name": "Bob"}

    bot.handle([message(photo=photo_sizes("big"), chat=sender)])
    bot.handle([message(photo=photo_sizes("big"), chat=sender)])

    assert [upload[3] for upload in uploads(frame)] == ["Bob", "Bob"]
    assert api.send_message.call_args_list[-1] == call(
        1, "In the queue: number 2 (/next shows the next one now)", parse_mode=""
    )


def test_handle_photo_with_a_caption(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot
) -> None:
    api.get_file.return_value.file_path = "photos/file_1.jpg"
    api.download_file.return_value = b"JPEG"

    bot.handle([message(photo=photo_sizes("big"), caption="2h keep At the beach")])

    assert uploads(frame)[0][2] == Options("2h", True, "At the beach")


def test_album_with_one_caption(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot
) -> None:
    api.get_file.return_value.file_path = "photos/file_1.jpg"
    api.download_file.return_value = b"JPEG"
    album: dict[str, Any] = {"photo": photo_sizes("big"), "media_group_id": "a1"}

    bot.handle(
        [
            message(**album),
            message(**album, caption="18:00 Wedding"),
            message(**album),
        ]
    )

    wedding = Options("18:00", False, "Wedding")
    assert [upload[2] for upload in uploads(frame)] == [Options(), wedding, wedding]
    # the caption came later: the photo that waits already gets it too
    assert [upload.options for upload in frame.uploads.waiting()] == [wedding] * 3
    api.send_message.assert_called_once()  # one answer for the album


def test_albums_remembered(
    frame: FakeFrame,
    api: MagicMock,
    bot: TelegramBot,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(telegram, "ALBUMS", 1)
    api.get_file.return_value.file_path = "photos/file_1.jpg"
    api.download_file.return_value = b"JPEG"

    for group in ("a1", "a2", "a1"):
        bot.handle([message(photo=photo_sizes("big"), media_group_id=group)])

    assert list(bot.albums) == ["a1"]  # the oldest one forgotten: answered again
    assert api.send_message.call_count == 3


@pytest.mark.parametrize(
    ("chat", "who"),
    [
        ({"username": "bob", "first_name": "Bob"}, "Telegram chat 1 (bob)"),
        ({"first_name": "Bob"}, "Telegram chat 1 (Bob)"),
        ({"title": "Family", "type": "group"}, "Telegram chat 1 (Family)"),
        ({}, "Telegram chat 1"),
    ],
)
def test_audit_names_the_chat(
    api: MagicMock,
    bot: TelegramBot,
    caplog: pytest.LogCaptureFixture,
    chat: dict[str, str],
    who: str,
) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")
    api.get_file.return_value.file_path = "photos/file_1.jpg"
    api.download_file.return_value = b"JPEG"
    sender = {"id": 1, "type": "private"} | chat

    bot.handle([message(photo=photo_sizes("big"), chat=sender)])
    bot.handle([message(text="/next", chat=sender)])

    assert f"{who}: photo uploaded" in caplog.messages
    assert f"{who}: command next" in caplog.messages


def test_handle_document(frame: FakeFrame, api: MagicMock, bot: TelegramBot) -> None:
    api.get_file.return_value.file_path = "documents/file_2.png"
    api.download_file.return_value = b"PNG"

    bot.handle([message(document=document(mime_type="image/png"))])

    api.get_file.assert_called_once_with("doc")
    assert uploads(frame) == [(b"PNG", "png", Options(), "", "")]


def test_handle_photo_busy(frame: FakeFrame, api: MagicMock, bot: TelegramBot) -> None:
    frame.busy = True  # the queue takes it: it waits for the change that runs
    api.get_file.return_value.file_path = "photos/file_1.jpg"
    api.download_file.return_value = b"JPEG"

    bot.handle([message(photo=photo_sizes("big"))])

    assert len(uploads(frame)) == 1


def test_handle_photo_without_path(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot
) -> None:
    api.get_file.return_value.file_path = None

    bot.handle([message(photo=photo_sizes("big"))])

    api.download_file.assert_not_called()
    assert uploads(frame) == []
    api.send_message.assert_called_once_with(1, "Error", parse_mode="")


def test_handle_photo_download_error(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot, caplog: pytest.LogCaptureFixture
) -> None:
    api.get_file.return_value.file_path = "photos/file_1.jpg"
    api.download_file.side_effect = requests.ConnectionError(
        f"url /file/bot{TOKEN}/photos/file_1.jpg"
    )

    bot.handle([message(photo=photo_sizes("big"))])

    assert uploads(frame) == []
    api.send_message.assert_called_once_with(1, "Error", parse_mode="")
    assert f"Telegram bot error: url /file/bot{HIDDEN}/" in caplog.text
    assert TOKEN not in caplog.text


def test_handle_error_reply_fails(
    api: MagicMock, bot: TelegramBot, caplog: pytest.LogCaptureFixture
) -> None:
    api.send_message.side_effect = ApiTelegramException(  # type: ignore[no-untyped-call]
        "sendMessage", "", {"error_code": 400, "description": "Bad Request"}
    )

    bot.handle([message(text="/ping"), message(text="/ping")])

    # both messages handled, the failing reply is only logged
    assert api.send_message.call_count == 4
    assert caplog.text.count("Telegram bot error:") == 2


# --------------------------------------------------------------- buttons


def press(data: str, chat_id: int = 1) -> CallbackQuery:
    parsed: CallbackQuery = CallbackQuery.de_json(  # type: ignore[no-untyped-call]
        {
            "id": "42",
            "from": {"id": 9, "is_bot": False, "first_name": "Bob"},
            "chat_instance": "x",
            "data": data,
            "message": {
                "message_id": 1,
                "date": 0,
                "chat": {"id": chat_id, "type": "private", "first_name": "Bob"},
            },
        }
    )
    return parsed


def test_keyboard() -> None:
    markup = keyboard([Button("A", "a"), Button("B", "b 2")])

    assert markup is not None
    data = markup.to_dict()  # type: ignore[no-untyped-call]
    assert data == {
        "inline_keyboard": [
            [{"text": "A", "callback_data": "a"}, {"text": "B", "callback_data": "b 2"}]
        ]
    }
    assert keyboard([]) is None


def test_chat_send_photo_with_buttons(api: MagicMock, tmp_path: Path) -> None:
    photo = tmp_path / "photo.bmp"
    photo.write_bytes(b"BM")

    TelegramChat(api, 5).send_photo(photo, [Button("A", "a")])

    markup = api.send_photo.call_args.kwargs["reply_markup"]
    data = markup.to_dict()
    assert data["inline_keyboard"][0][0]["callback_data"] == "a"


def test_chat_send_image(api: MagicMock) -> None:
    TelegramChat(api, 5).send_image(b"PNG", "Last 24 h")

    api.send_chat_action.assert_called_once_with(5, "upload_photo")
    api.send_photo.assert_called_once_with(5, b"PNG", caption="Last 24 h")


def test_presses_are_handled(api: MagicMock, bot: TelegramBot) -> None:
    api.register_callback_query_handler.assert_called_once_with(
        bot.handle_press, func=telegram.every_press
    )
    assert telegram.every_press(press("next"))


def test_handle_press(
    frame: FakeFrame,
    api: MagicMock,
    bot: TelegramBot,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bot.handle_press(press("next"))

    assert ("next_photo",) in frame.calls
    api.answer_callback_query.assert_called_once_with("42", "OK")
    assert "Telegram chat 1 (Bob): command next" in caplog.messages


def test_handle_press_sending_a_photo(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot, tmp_path: Path
) -> None:
    frame.original = tmp_path / "original.jpg"
    frame.original.write_bytes(b"JPEG")

    bot.handle_press(press("original"))

    api.send_photo.assert_called_once()
    api.answer_callback_query.assert_called_once_with("42", None)  # no popup


def test_handle_press_in_a_not_allowed_chat(
    frame: FakeFrame,
    api: MagicMock,
    bot: TelegramBot,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bot.handle_press(press("next", chat_id=99))

    assert ("next_photo",) not in frame.calls
    api.answer_callback_query.assert_called_once_with(
        "42", "This chat is not allowed to control the frame"
    )
    assert "button pressed in a not allowed chat 99" in caplog.text


def test_handle_press_error(
    frame: FakeFrame,
    api: MagicMock,
    bot: TelegramBot,
    caplog: pytest.LogCaptureFixture,
) -> None:
    api.answer_callback_query.side_effect = [OSError("offline"), None]
    frame.original = Path("/missing/original.jpg")  # sending it fails

    bot.handle_press(press("original"))
    bot.handle_press(press("next"))  # a failed answer doesn't stop the bot

    assert "Telegram bot error: " in caplog.text
    assert api.answer_callback_query.call_args_list[0].args == ("42", "Error")


def test_handle_press_without_a_message(
    api: MagicMock, bot: TelegramBot, caplog: pytest.LogCaptureFixture
) -> None:
    pressed = press("next")
    pressed.message = None

    bot.handle_press(pressed)

    assert "The pressed button has no message" in caplog.text
    api.answer_callback_query.assert_called_once_with("42", "Error")


def test_handle_press_long_answer(
    frame: FakeFrame, api: MagicMock, bot: TelegramBot
) -> None:
    with patch.object(bot.commands, "press", return_value="x" * 300):
        bot.handle_press(press("next"))

    api.answer_callback_query.assert_called_once_with("42", "x" * 200)
