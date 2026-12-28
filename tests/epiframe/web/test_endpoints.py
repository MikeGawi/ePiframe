import json
import time
from datetime import datetime, timedelta
from http import HTTPStatus
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests_mock
from flask.testing import FlaskClient
from PIL import Image

from epiframe.config import paths
from epiframe.core import system
from epiframe.core.system import Memory, Usage
from epiframe.photos.index import PhotoIndex
from epiframe.service import unclean
from epiframe.service.frame import Frame, Trigger
from epiframe.service.temporary_commands import OFF_HOURS
from epiframe.sources.local import (
    FOLDER_KEY,
    LOCAL_SOURCE,
    PASS_KEY,
    SEEN_KEY,
    SETTINGS_KEY,
)
from epiframe.stats.store import MetricsStore
from epiframe.temporary.model import Kind as ContentKind
from epiframe.temporary.model import Layout
from epiframe.uploads.queue import Options
from epiframe.version import VERSION
from epiframe.web.endpoints import BUSY_ERROR, ImageQuery, image_file
from tests.epiframe.web.conftest import Checker, MakeWeb


def photo(path: Path, color: str = "red", size: tuple[int, int] = (8, 6)) -> Path:
    Image.new("RGB", size, color).save(path)
    return path


# ------------------------------------------------------------------------ images


@pytest.fixture
def photos(frame: Frame) -> dict[str, Path]:
    return {
        "converted": photo(frame.path("photo_convert_filename")),
        "thumb_converted": photo(frame.path("thumb_photo_convert_filename")),
        "original": photo(frame.download_file("png")),
        "thumb_original": photo(frame.path("thumb_photo_download_name")),
    }


@pytest.mark.parametrize(
    ("query", "name"),
    [
        (ImageQuery(), "converted"),
        (ImageQuery(thumb=True), "thumb_converted"),
        (ImageQuery(original=True), "original"),
        (ImageQuery(thumb=True, original=True), "thumb_original"),
    ],
)
def test_image_file(
    frame: Frame, photos: dict[str, Path], query: ImageQuery, name: str
) -> None:
    assert image_file(frame, query) == photos[name]


@pytest.mark.parametrize(
    ("url", "mimetype"),
    [
        ("/api/get_image", "image/bmp"),
        ("/api/get_image?original", "image/png"),
        ("/api/get_image?original=&thumb=", "image/jpeg"),
        ("/api/get_image?original=1&thumb=1", "image/jpeg"),
        ("/api/get_image?original=0", "image/bmp"),
    ],
)
def test_get_image(
    client: FlaskClient, photos: dict[str, Path], url: str, mimetype: str
) -> None:
    response = client.get(url)

    assert response.status_code == HTTPStatus.OK
    assert response.mimetype == mimetype
    response.close()


def test_no_image(client: FlaskClient, check: Checker) -> None:
    response = client.get("/api/get_image?thumb")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert check(response, "/api/get_image") == {"error": "No photo!"}


def test_upload_photo(
    client: FlaskClient, frame: Frame, triggers: list[Trigger], check: Checker
) -> None:
    data = {"file": (BytesIO(b"jpeg data"), "Holiday.JPG")}

    response = client.post("/api/upload_photo", data=data)

    assert response.status_code == HTTPStatus.OK
    assert check(response, "/api/upload_photo", "post") == {
        "status": "OK",
        "position": 1,
        "now": True,
    }
    (upload,) = frame.uploads.waiting()
    assert frame.uploads.path(upload).read_bytes() == b"jpeg data"
    assert upload.file.endswith(".jpg")
    assert upload.options == Options()
    assert triggers == [Trigger.NEXT_PHOTO]


def test_upload_with_options_while_busy(
    client: FlaskClient, frame: Frame, triggers: list[Trigger], check: Checker
) -> None:
    first = {"file": (BytesIO(b"jpeg data"), "Holiday.jpg")}
    data = {
        "file": (BytesIO(b"png data"), "Wedding.png"),
        "time": "2h",
        "keep": "1",
        "caption": " Our  wedding ",
    }

    with frame.changing():  # it waits in the queue: not refused
        client.post("/api/upload_photo", data=first)
        response = client.post("/api/upload_photo", data=data)

    assert check(response, "/api/upload_photo", "post") == {
        "status": "OK",
        "position": 2,
        "now": False,
    }
    assert frame.uploads.waiting()[1].options == Options("2h", True, "Our wedding")
    assert triggers == [Trigger.NEXT_PHOTO]  # only for the first one


def test_upload_wrong_time(
    client: FlaskClient, frame: Frame, triggers: list[Trigger], check: Checker
) -> None:
    data = {"file": (BytesIO(b"jpeg data"), "Holiday.jpg"), "time": "soon"}

    response = client.post("/api/upload_photo", data=data)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert check(response, "/api/upload_photo", "post") == {
        "error": "Wrong time 'soon': use e.g. 30m, 2h, 1d or 18:00"
    }
    assert frame.uploads.waiting() == []
    assert triggers == []


def test_upload_unknown_file(
    client: FlaskClient, triggers: list[Trigger], check: Checker
) -> None:
    data = {"file": (BytesIO(b"text"), "notes.txt")}

    response = client.post("/api/upload_photo", data=data)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert check(response, "/api/upload_photo", "post") == {
        "error": "Unknown file type 'notes.txt'!"
    }
    assert triggers == []  # 1.x redisplayed the old photo


def test_upload_without_file(client: FlaskClient) -> None:
    response = client.post("/api/upload_photo")

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json == {"error": "Missing parameter 'file'"}


def test_upload_needs_post(client: FlaskClient, check: Checker) -> None:
    response = client.get("/api/upload_photo")

    assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert response.json == {"error": "Method Not Allowed"}


# ------------------------------------------------------------------------ status


def test_get_status(client: FlaskClient, frame: Frame, check: Checker) -> None:
    converted = photo(frame.path("thumb_photo_convert_filename"))
    with (
        patch.object(system, "memory", return_value=Memory(Usage(1, 4), Usage(0, 0))),
        patch.object(system, "load_average", return_value=(0.5, 0.25, 0.125)),
        patch.object(system, "uptime", return_value=timedelta(days=1, seconds=5)),
        patch.object(system, "temperature", return_value=48.3),
        patch.object(system, "service_running", return_value=True),
    ):
        response = client.get("/api/get_status")

    json = check(response, "/api/get_status")
    assert json == {
        "converted": converted.stat().st_mtime,
        "original": 0,
        "load": "0.50 0.25 0.12",
        "mem": "25%",
        "service": "Running",
        "state": "Idle",
        "temp": "48.3°C",
        "update": frame.next_update_text(),
        "uptime": "up 1 day",
        "version": VERSION,
        "indexing": "",
        "unclean": "",
        "new_version": "",
        "new_version_url": "",
    }


def save_release(tag: str, version: str = VERSION) -> None:
    url = f"https://github.com/MikeGawi/ePiframe/releases/tag/{tag}"
    Path(paths.RELEASE_FILE).write_text(
        json.dumps(
            {"version": version, "checked": 1, "newest": {"tag": tag, "url": url}}
        )
    )


def test_status_shows_a_new_version(client: FlaskClient) -> None:
    save_release("v9.0.0")

    status = client.get("/api/get_status").json
    page = client.get("/_status").text

    assert status is not None
    assert status["new_version"] == "v9.0.0"
    assert status["new_version_url"].endswith("/releases/tag/v9.0.0")
    assert (
        f'<a href="{status["new_version_url"]}" target="_blank" rel="noopener">'
        "v9.0.0 available</a>"
    ) in page


def test_status_without_the_version_check(make_web: MakeWeb) -> None:
    save_release("v9.0.0")
    client = make_web(check_new_version="0").app.test_client()

    status = client.get("/api/get_status").json

    assert status is not None
    assert status["new_version"] == ""
    assert "Update:" not in client.get("/_status").text


def test_status_ignores_a_check_of_another_version(client: FlaskClient) -> None:
    save_release("v9.0.0", version="v1.0.0")

    status = client.get("/api/get_status").json

    assert status is not None
    assert status["new_version"] == ""


def test_status_shows_an_unclean_stop(client: FlaskClient) -> None:
    unclean.started(boot="a")
    unclean.started(boot="b", now=time.time())  # no stop before another boot

    status = client.get("/api/get_status").json
    page = client.get("/_status").text

    assert status is not None
    assert status["unclean"].startswith("Power cut or hang before ")
    assert f'<dd class="unclean text-warning">{status["unclean"]}</dd>' in page


def test_status_shows_the_background_indexing(
    client: FlaskClient, frame: Frame
) -> None:
    with PhotoIndex(frame.config.get("photo_db_file")) as index:
        index.set_source_state(
            LOCAL_SOURCE,
            {
                PASS_KEY: "x",
                SETTINGS_KEY: "x",  # an earlier full scan with these settings
                SEEN_KEY + "a": "",
                FOLDER_KEY + "a": "1",
                FOLDER_KEY + "b": "2",
            },
        )

    status = client.get("/api/get_status").json
    page = client.get("/_status").text

    assert status is not None
    assert status["indexing"] == "Local: 1 of about 2 folders"
    assert '<dd class="indexing">Local: 1 of about 2 folders</dd>' in page


def test_get_stats(make_web: MakeWeb, tmp_path: Path, check: Checker) -> None:
    web = make_web(units="imperial")
    MetricsStore(web.frame.stats_file).add({"load1": 0.5, "temperature": 50, "cpu": 7})
    query = {"metrics": "load1,temperature", "period": "day"}

    response = web.app.test_client().get("/api/get_stats", query_string=query)

    json = check(response, "/api/get_stats")
    assert (json["period"], json["step"], len(json["time"])) == ("day", 10, 1)
    assert [
        (metric["name"], metric["unit"], metric["values"]) for metric in json["metrics"]
    ] == [("load1", "", [0.5]), ("temperature", "°F", [122.0])]


def test_get_stats_without_data(client: FlaskClient, frame: Frame) -> None:
    json = client.get("/api/get_stats?period=year").json

    assert json is not None
    assert (json["period"], json["time"]) == ("year", [])
    assert all(metric["values"] == [] for metric in json["metrics"])
    assert not frame.stats_file.exists()


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("period=hour", "Wrong period 'hour', use one of: day, week"),
        ("metrics=x,cpu,y", "Unknown metrics: x, y"),
    ],
)
def test_get_stats_bad_request(
    client: FlaskClient, check: Checker, query: str, error: str
) -> None:
    response = client.get(f"/api/get_stats?{query}")

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert check(response, "/api/get_stats")["error"].startswith(error)


def test_get_log(client: FlaskClient, frame: Frame) -> None:
    log = Path(frame.config.get("log_files"))
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("12:00:00 : test message\n")

    response = client.get("/api/get_log")

    assert response.mimetype == "text/plain"
    assert response.text == "12:00:00 : test message\n"


def test_get_log_without_file(client: FlaskClient, frame: Frame) -> None:
    assert client.get("/api/get_log").text == ""
    assert not Path(frame.config.get("log_files")).exists()  # 1.x created it


# ----------------------------------------------------------------------- control


def test_action_next(
    client: FlaskClient, triggers: list[Trigger], check: Checker
) -> None:
    response = client.get("/api/action=next")

    assert check(response, "/api/action=<action>") == {"status": "OK"}
    assert triggers == [Trigger.NEXT_PHOTO]


@pytest.mark.parametrize(
    ("action", "command"),
    [("restart", "restart_service"), ("reboot", "reboot"), ("poweroff", "power_off")],
)
def test_system_actions(client: FlaskClient, action: str, command: str) -> None:
    with patch.object(system, command) as run:
        response = client.get(f"/api/action={action}")

    assert response.json == {"status": "OK"}
    run.assert_called_once_with()


def test_unknown_action(client: FlaskClient, check: Checker) -> None:
    response = client.get("/api/action=do_a_flip")

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert check(response, "/api/action=<action>") == {
        "error": "Unknown action 'do_a_flip'!"
    }


def test_action_next_while_busy(
    client: FlaskClient, frame: Frame, triggers: list[Trigger], check: Checker
) -> None:
    with frame.changing():
        response = client.get("/api/action=next")

    assert response.status_code == HTTPStatus.CONFLICT
    assert check(response, "/api/action=<action>") == {"error": BUSY_ERROR}
    assert triggers == []


def test_action_only_for_the_bot(client: FlaskClient) -> None:
    response = client.get("/api/action=display")  # the API has display_power

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json == {"error": "Unknown action 'display'!"}


def test_action_longer(client: FlaskClient, frame: Frame, check: Checker) -> None:
    response = client.get("/api/action=longer?argument=3")

    assert check(response, "/api/action=<action>") == {"status": "OK"}
    assert frame.multiplier.read() == 3


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("", "Missing parameter 'argument'"),
        ("?argument=0", "Invalid number"),
        ("?argument=x", "Invalid number"),
    ],
)
def test_action_longer_wrong_argument(
    client: FlaskClient, frame: Frame, check: Checker, query: str, error: str
) -> None:
    response = client.get(f"/api/action=longer{query}")

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert check(response, "/api/action=<action>") == {"error": error}
    assert frame.multiplier.read() <= 0


def test_get_commands(client: FlaskClient, check: Checker) -> None:
    response = client.get("/api/get_commands")

    commands = check(response, "/api/get_commands")["commands"]
    assert [command["name"] for command in commands] == [
        "next",
        "previous",
        "longer",
        "hold",
        "message",
        "image",
        "queue",
        "resume",
        "display",
        "clean",
        "restart",
        "reboot",
        "update",
        "poweroff",
        "storage",
        "weather",
        "filter",
        "interval",
        "times",
        "sleep",
    ]
    assert commands[2] == {
        "name": "longer",
        "description": "Show the current photo # times longer",
        "level": "control",
        "argument": "times",
        "api": True,
        "bot": True,
        "button": True,
        "plugin": "",
    }
    assert {command["name"]: command["level"] for command in commands}["reboot"] == (
        "admin"
    )


def test_no_action(client: FlaskClient) -> None:
    response = client.get("/api/action=")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json == {"error": "Not Found"}


@pytest.mark.parametrize(("on", "state"), [(True, "1"), (False, "0"), (None, "0")])
def test_display_power_state(
    client: FlaskClient, hdmi: MagicMock, check: Checker, on: bool | None, state: str
) -> None:
    hdmi.state.return_value = on

    response = client.get("/api/display_power=")

    assert check(response, "/api/display_power=") == {"state": state}


@pytest.mark.parametrize(
    ("value", "on"),
    [("0", False), ("false", False), ("OFF", False), ("1", True), ("on", True)],
)
def test_display_power(
    client: FlaskClient, hdmi: MagicMock, check: Checker, value: str, on: bool
) -> None:
    response = client.get(f"/api/display_power={value}")

    assert check(response, "/api/display_power=<power>") == {"status": "OK"}
    hdmi.set.assert_called_once_with(on)


def test_display_power_wrong(client: FlaskClient, hdmi: MagicMock) -> None:
    response = client.get("/api/display_power=dim")

    assert response.status_code == HTTPStatus.BAD_REQUEST
    hdmi.set.assert_not_called()


# --------------------------------------------------------- temporary content


@pytest.fixture
def working(frame: Frame) -> Frame:
    frame.working = lambda now=None: True  # type: ignore[method-assign]
    return frame


def test_show_message(
    client: FlaskClient, working: Frame, triggers: list[Trigger], check: Checker
) -> None:
    started = datetime.now().astimezone()

    response = client.get("/api/show_message?text=Dinner&time=30m&layout=strip")

    assert check(response, "/api/show_message") == {"status": "OK"}
    assert triggers == [Trigger.TEMPORARY]
    content = working.temporary
    assert content is not None
    assert (content.kind, content.text, content.layout) == (
        ContentKind.MESSAGE,
        "Dinner",
        Layout.STRIP,
    )
    assert started + timedelta(minutes=29) < content.until
    assert content.until <= datetime.now().astimezone() + timedelta(minutes=30)


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("text=", "Missing parameter 'text'"),
        ("text=Hi&time=soon", "Wrong time 'soon': use e.g. 30m, 2h, 1d or 18:00"),
        ("text=Hi&layout=box", "Wrong layout 'box', expected screen or strip"),
        ("text=" + "x" * 201, "The message is longer than 200 characters"),
    ],
)
@pytest.mark.usefixtures("working")
def test_show_message_wrong(
    client: FlaskClient, triggers: list[Trigger], check: Checker, query: str, error: str
) -> None:
    response = client.get(f"/api/show_message?{query}")

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert check(response, "/api/show_message") == {"error": error}
    assert triggers == []


def test_show_message_off_hours(
    client: FlaskClient,
    frame: Frame,
    check: Checker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frame.working = lambda now=None: False  # type: ignore[method-assign]
    monkeypatch.setattr(Frame, "triggers_enabled", property(lambda self: False))

    response = client.get("/api/show_message?text=Dinner")

    assert response.status_code == HTTPStatus.CONFLICT
    assert check(response, "/api/show_message") == {"error": OFF_HOURS}


IMAGE_URL = "http://ha.local:8123/local/doorbell.jpg"


def test_show_image(
    client: FlaskClient, working: Frame, triggers: list[Trigger], check: Checker
) -> None:
    data = BytesIO()
    Image.new("RGB", (8, 8), "red").save(data, "PNG")
    with requests_mock.Mocker() as web:
        web.get(IMAGE_URL, content=data.getvalue())
        response = client.get(f"/api/show_image?url={IMAGE_URL}&time=2m")

    assert check(response, "/api/show_image") == {"status": "OK"}
    assert triggers == [Trigger.TEMPORARY]
    content = working.temporary
    assert content is not None
    assert content.kind is ContentKind.IMAGE
    assert Path(content.image).read_bytes() == data.getvalue()


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("url=", "Missing parameter 'url'"),
        ("url=file:///etc/passwd", "Not an http or https address: file:///etc/passwd"),
        (f"url={IMAGE_URL}&time=x", "Wrong time 'x': use e.g. 30m, 2h, 1d or 18:00"),
    ],
)
@pytest.mark.usefixtures("working")
def test_show_image_wrong(
    client: FlaskClient, triggers: list[Trigger], check: Checker, query: str, error: str
) -> None:
    response = client.get(f"/api/show_image?{query}")

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert check(response, "/api/show_image") == {"error": error}
    assert triggers == []
