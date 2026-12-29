import os
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from epiframe.config import paths
from epiframe.config.property import ConfigError
from epiframe.core import pidfile, system
from epiframe.display.hdmi import HdmiPower
from epiframe.photos.info import PhotoInfo, info_file
from epiframe.service.frame import (
    HELD,
    NEVER,
    Frame,
    Request,
    Trigger,
    Wake,
    next_update_text,
    timestamp_text,
)
from epiframe.service.hold import FOREVER
from epiframe.temporary.model import Content, Kind
from epiframe.uploads.queue import Added, Options
from tests.epiframe.service.conftest import MakeFrame, write_config

# a Wednesday
NOON = datetime(2026, 11, 25, 12, 0).astimezone()

TOKEN = "1:abc"  # noqa: S105 (fake)


# ------------------------------------------------------------------ helpers


def test_trigger_arguments() -> None:
    assert Trigger.NEXT_PHOTO.arguments == ("prepare",)
    assert Trigger.REDISPLAY.arguments == ("prepare", "--again")
    assert Trigger.CALIBRATE.arguments == ("prepare", "--calibrate")
    assert all(Trigger)  # members are true: the service checks "if trigger"


def test_timestamp_text() -> None:
    assert timestamp_text(datetime(2026, 11, 25, 7, 5, 3, 999)) == (
        "2026-11-25 at 07:05:03"
    )


@pytest.mark.parametrize(
    ("delta", "expected"),
    [
        (timedelta(minutes=5), "at 12:05:00\nin 5 mins 0 secs"),
        (timedelta(seconds=59.9), "at 12:00:59\nin 0 mins 59 secs"),
        (timedelta(hours=1, seconds=5), "at 13:00:05\nin 1 hours 0 mins 5 secs"),
        (
            timedelta(days=1, seconds=5),
            "2026-11-26 at 12:00:05\nin 1 days 0 hours 0 mins 5 secs",
        ),
        (
            timedelta(days=2, hours=3, minutes=4, seconds=5),
            "2026-11-27 at 15:04:05\nin 2 days 3 hours 4 mins 5 secs",
        ),
        (timedelta(hours=13), "2026-11-26 at 01:00:00\nin 13 hours 0 mins 0 secs"),
        # the time has come: the photo is changing (the next time is set after it)
        (timedelta(), "at 12:00:00\nnow (changing the photo)"),
        (-timedelta(minutes=1), "at 11:59:00\nnow (changing the photo)"),
    ],
)
def test_next_update_text(delta: timedelta, expected: str) -> None:
    assert next_update_text(NOON + delta, NOON) == expected


def test_next_update_text_never() -> None:
    assert next_update_text(None, NOON) == NEVER


def test_next_update_text_on_hold() -> None:
    assert next_update_text(None, NOON, held=True) == HELD
    assert next_update_text(NOON + timedelta(hours=2), NOON, held=True) == (
        "at 14:00:00 (on hold)\nin 2 hours 0 mins 0 secs"
    )


# ------------------------------------------------------------- configuration


def test_init(make_frame: MakeFrame, tmp_path: Path, plugins: MagicMock) -> None:
    (tmp_path / "time").write_text("3")  # left by the previous run

    frame = make_frame()

    # epiframe status makes a frame too: it must not shorten the photo's time
    assert (tmp_path / "time").read_text() == "3"
    assert frame.config_file == tmp_path / "config.cfg"
    assert frame.root == tmp_path
    assert frame.plugins is plugins.return_value
    plugins.assert_called_once_with(tmp_path / "plugins", frame.config)
    assert frame.next_update is None  # the photo scheduler sets it


def test_init_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plugins: MagicMock
) -> None:
    monkeypatch.chdir(tmp_path)  # the default config file is relative to it

    frame = Frame(lambda trigger: None)

    assert frame.config_file == Path(paths.CONFIG_FILE)
    assert frame.root == paths.EPIFRAME_DIR
    assert isinstance(frame.hdmi, HdmiPower)
    plugins.assert_called_once_with(Path(paths.PLUGINS_DIR), frame.config)


def test_config_error(tmp_path: Path, plugins: MagicMock) -> None:
    (tmp_path / "config.cfg").mkdir()

    with pytest.raises(ConfigError, match=r"Error loading .*config\.cfg configuration"):
        Frame(lambda trigger: None, tmp_path / "config.cfg", tmp_path)


def test_refresh_unchanged(frame: Frame) -> None:
    config = frame.config

    frame.refresh()

    assert frame.config is config


def test_refresh_changed(frame: Frame) -> None:
    config = frame.config
    write_config(frame.config_file, slide_interval="120")
    os.utime(frame.config_file, (0, 1))

    frame.refresh()

    assert frame.config is not config
    assert frame.slide_interval == 120


def test_refresh_missing_file(frame: Frame) -> None:
    config = frame.config
    frame.config_file.unlink()

    frame.refresh()

    assert frame.config is not config
    assert frame.config_file.exists()  # created from the default


def test_settings(make_frame: MakeFrame) -> None:
    frame = make_frame(
        slide_interval="300",
        units="imperial",
        token=TOKEN,
        chat_id="1,2",
        interval_mult="0",
        interval_max_mult="7",
        allow_triggers="0",
        use_web="0",
        use_telebot="1",
        show_stats="0",
        stats_db_file="data/stats.db",
    )

    assert frame.slide_interval == 300
    assert frame.metric is False
    assert frame.temperature_text(80) == "176.0\N{DEGREE SIGN}F"
    assert frame.token == TOKEN
    assert frame.chat_id == "1,2"
    assert frame.interval_enabled is False
    assert frame.max_interval == 7
    assert frame.triggers_enabled is False
    assert frame.web_enabled is False
    assert frame.telegram_enabled is True
    assert frame.stats_enabled is False
    assert frame.stats_file == Path("data/stats.db")
    assert frame.log_file == Path("logs/ePiframe.log")


def test_settings_other_values(make_frame: MakeFrame) -> None:
    frame = make_frame(units="metric", interval_mult="1", allow_triggers="1")

    assert frame.metric is True
    assert frame.webhook_photo is False
    assert (frame.webhook_url, frame.webhook_secret) == ("", "")
    assert frame.temperature_text(80) == "80.0\N{DEGREE SIGN}C"
    assert frame.interval_enabled is True
    assert frame.triggers_enabled is True


# -------------------------------------------------------------- photo change


def test_state_idle(frame: Frame) -> None:
    assert frame.busy is False
    assert frame.state == "Idle"


def test_state_busy(frame: Frame, tmp_path: Path) -> None:
    (tmp_path / "pid").write_text("123")

    with patch.object(pidfile, "process_command", return_value="python3 -m epiframe"):
        assert frame.busy is True
        assert frame.state == "Busy"


def test_file_of_a_killed_update_is_not_busy(frame: Frame, tmp_path: Path) -> None:
    (tmp_path / "pid").write_text("123")

    with patch.object(pidfile, "process_command", return_value=None):
        assert frame.busy is False


def test_busy_while_the_service_changes_the_photo(frame: Frame) -> None:
    with frame.changing():
        assert frame.busy is True
        assert frame.state == "Busy"

    assert frame.busy is False


def test_changing_ends_after_an_error(frame: Frame) -> None:
    with pytest.raises(RuntimeError), frame.changing():
        raise RuntimeError("display hangs")

    assert frame.busy is False


def test_working(frame: Frame) -> None:
    assert frame.working(NOON) is True
    assert frame.working(NOON.replace(hour=21)) is False


def test_working_now(make_frame: MakeFrame) -> None:
    always = make_frame(start_times=",".join(["0:00"] * 7), stop_times="-,-,-,-,-,-,-")

    assert always.working() is True


def test_schedule_next(make_frame: MakeFrame) -> None:
    frame = make_frame(slide_interval="600")
    frame.timetable.changed = NOON

    frame.schedule_next(NOON + timedelta(minutes=4))

    assert frame.next_update == NOON + timedelta(minutes=10)


@pytest.mark.parametrize(("enabled", "minutes"), [("1", 30), ("0", 10)])
def test_schedule_next_multiplied(
    make_frame: MakeFrame, tmp_path: Path, enabled: str, minutes: int
) -> None:
    frame = make_frame(slide_interval="600", interval_mult=enabled)
    frame.timetable.changed = NOON
    (tmp_path / "time").write_text("3")

    frame.schedule_next(NOON)

    assert frame.next_update == NOON + timedelta(minutes=minutes)


@pytest.mark.parametrize(("multiplier", "hour"), [("", 14), ("2", 16)])
def test_schedule_next_at_times(
    make_frame: MakeFrame, tmp_path: Path, multiplier: str, hour: int
) -> None:
    frame = make_frame(change_times="14:00,16:00")
    frame.timetable.changed = NOON
    (tmp_path / "time").write_text(multiplier)

    frame.schedule_next(NOON)

    assert frame.next_update == NOON.replace(hour=hour)


def test_schedule_next_never(make_frame: MakeFrame) -> None:
    frame = make_frame(start_times="-,-,-,-,-,-,-")

    frame.schedule_next()

    assert frame.next_update is None
    assert frame.next_update_text(NOON) == NEVER


def test_restore(frame: Frame, tmp_path: Path) -> None:
    frame.timetable.photo_changed(NOON)
    (tmp_path / "time").write_text("3")
    (tmp_path / "photo.bmp").write_bytes(b"BM")
    frame.timetable.changed = None

    assert frame.restore() is True

    assert frame.timetable.changed == NOON
    assert frame.multiplier.read() == 3  # the photo stays as long as it should


@pytest.mark.parametrize("changed", [True, False])
def test_restore_without_a_photo(frame: Frame, tmp_path: Path, changed: bool) -> None:
    if changed:  # but the converted photo is gone
        frame.timetable.photo_changed(NOON)
    else:
        (tmp_path / "photo.bmp").write_bytes(b"BM")
    (tmp_path / "time").write_text("3")

    assert frame.restore() is False

    assert frame.timetable.changed is None
    assert frame.multiplier.read() == 0


def test_hold_and_release(frame: Frame, triggers: list[Request]) -> None:
    frame.timetable.photo_changed(NOON)
    states = [frame.held]

    frame.hold(FOREVER)
    frame.schedule_next(NOON)

    states.append(frame.held)
    assert frame.next_update_text(NOON) == HELD
    frame.release()
    frame.schedule_next()
    assert [*states, frame.held] == [False, True, False]
    assert frame.next_update is not None  # the photo's time has passed
    assert triggers == [Wake.CHECK] * 2  # at once, not within a minute


def test_next_update_text_of_frame(make_frame: MakeFrame) -> None:
    frame = make_frame(slide_interval="600")
    frame.timetable.changed = NOON
    frame.schedule_next(NOON)

    assert frame.next_update_text(NOON) == "at 12:10:00\nin 10 mins 0 secs"
    assert frame.next_update_text().startswith(("at ", "2026-11-25 at "))


@pytest.mark.parametrize(
    ("action", "trigger"),
    [
        ("next_photo", Trigger.NEXT_PHOTO),
        ("previous_photo", Trigger.PREVIOUS),
        ("redisplay", Trigger.REDISPLAY),
        ("calibrate", Trigger.CALIBRATE),
        ("test_pattern", Trigger.TEST_PATTERN),
    ],
)
def test_triggers(
    frame: Frame,
    triggers: list[Trigger],
    tmp_path: Path,
    action: str,
    trigger: Trigger,
) -> None:
    (tmp_path / "time").write_text("3")

    getattr(frame, action)()

    assert triggers == [trigger]
    assert not (tmp_path / "time").exists()


# --------------------------------------------------------------------- files


@pytest.fixture
def photos(make_frame: MakeFrame, tmp_path: Path) -> Frame:
    (tmp_path / "convert").mkdir()
    return make_frame(photo_convert_path=str(tmp_path / "convert"))


def test_path(photos: Frame, tmp_path: Path) -> None:
    assert photos.path("photo_convert_filename") == tmp_path / "convert" / "photo.bmp"


def test_file_and_modified(photos: Frame, tmp_path: Path) -> None:
    assert photos.file("thumb_photo_convert_filename") is None
    assert photos.modified("thumb_photo_convert_filename") == 0
    assert photos.current_file() is None

    thumbnail = tmp_path / "convert" / "photo_thumb.jpg"
    thumbnail.write_bytes(b"JPEG")
    os.utime(thumbnail, (5, 5))
    (tmp_path / "convert" / "photo.bmp").write_bytes(b"BMP")

    assert photos.file("thumb_photo_convert_filename") == thumbnail
    assert photos.modified("thumb_photo_convert_filename") == 5
    assert photos.current_file() == tmp_path / "convert" / "photo.bmp"


def test_file_directory_is_not_a_file(photos: Frame, tmp_path: Path) -> None:
    (tmp_path / "convert" / "photo.bmp").mkdir()

    assert photos.current_file() is None


def test_download_file(photos: Frame, tmp_path: Path) -> None:
    assert photos.download_file("png") == tmp_path / "convert" / "origphoto.png"


def test_original_file(photos: Frame, tmp_path: Path) -> None:
    folder = tmp_path / "convert"
    assert photos.original_file() is None

    (folder / "origphoto_thumb.jpg").write_bytes(b"thumbnail, not the original")
    (folder / "origphoto.jpg").write_bytes(b"old")
    time.sleep(0.01)
    (folder / "origphoto.png").write_bytes(b"new")

    assert photos.original_file() == folder / "origphoto.png"


def test_original_file_name_with_glob_characters(
    make_frame: MakeFrame, tmp_path: Path
) -> None:
    frame = make_frame(photo_download_name="[orig]")
    (tmp_path / "o.jpg").write_bytes(b"not it")
    (tmp_path / "[orig].jpg").write_bytes(b"it")

    assert frame.original_file() == Path("[orig].jpg")


# ------------------------------------------------------------ system, screen


@pytest.mark.parametrize(
    ("action", "function"),
    [("reboot", "reboot"), ("power_off", "power_off"), ("restart", "restart_service")],
)
def test_system_actions(
    frame: Frame, monkeypatch: pytest.MonkeyPatch, action: str, function: str
) -> None:
    called = MagicMock(return_value=True)
    monkeypatch.setattr(system, function, called)

    getattr(frame, action)()

    called.assert_called_once_with()


@pytest.mark.parametrize(
    ("display_type", "control", "calls"),
    [("SPI", "1", 0), ("HDMI", "0", 0), ("HDMI", "1", 1)],
)
def test_power_display(
    make_frame: MakeFrame, display_type: str, control: str, calls: int
) -> None:
    frame = make_frame(display_type=display_type, control_display_power=control)

    frame.power_display(False)

    hdmi: MagicMock = frame.hdmi  # type: ignore[assignment]
    assert hdmi.set.call_count == calls
    if calls:
        hdmi.set.assert_called_once_with(False)


def test_commands_are_made_once(frame: Frame) -> None:
    commands = frame.commands

    assert frame.commands is commands
    assert [command.name for command in commands][:3] == ["next", "previous", "longer"]


def test_overlays_keep_the_display_time(
    frame: Frame, triggers: list[Trigger], tmp_path: Path
) -> None:
    (tmp_path / "time").write_text("3")

    frame.overlays()

    assert triggers == [Trigger.OVERLAYS]
    assert frame.multiplier.read() == 3


# --------------------------------------------------------- temporary content


def message(until: datetime) -> Content:
    return Content(Kind.MESSAGE, until, "Dinner")


def test_trigger_of_the_temporary_content() -> None:
    assert Trigger.TEMPORARY.arguments == ("prepare", "--temporary")


def test_show_and_end_temporary(frame: Frame, triggers: list[Request]) -> None:
    content = message(NOON + timedelta(hours=1))
    assert frame.temporary_file.read() is None

    frame.show_temporary(content)

    assert frame.temporary == content
    assert triggers == [Trigger.TEMPORARY]
    frame.end_temporary()
    assert frame.temporary is None


def test_next_update_text_with_temporary_content(make_frame: MakeFrame) -> None:
    frame = make_frame(slide_interval="600")
    frame.timetable.changed = NOON
    frame.schedule_next(NOON)
    frame.show_temporary(message(NOON + timedelta(hours=1)))

    assert frame.next_update_text(NOON) == "Message until 13:00\nthen the photo again"
    tomorrow = NOON + timedelta(days=1, hours=1)
    frame.show_temporary(Content(Kind.IMAGE, tomorrow))
    assert frame.next_update_text(NOON) == (
        "Image until 2026-11-26 13:00\nthen the photo again"
    )
    later = NOON + timedelta(days=2)
    assert "the photo again" not in frame.next_update_text(later)  # it has ended


def test_release_ends_the_temporary_content(
    frame: Frame, triggers: list[Request]
) -> None:
    now = datetime.now().astimezone()
    frame.show_temporary(message(now + timedelta(hours=1)))

    frame.release()

    content = frame.temporary
    assert content is not None  # the scheduler puts the photo back
    assert not content.active(datetime.now().astimezone())
    assert triggers == [Trigger.TEMPORARY, Wake.CHECK]


def test_extend_temporary(frame: Frame, triggers: list[Request]) -> None:
    now = datetime.now().astimezone()
    cover = Content(Kind.IMAGE, now + timedelta(minutes=5), owner="spotify")
    frame.show_temporary(cover)
    later = now + timedelta(minutes=30)

    assert frame.extend_temporary("spotify", later)
    assert frame.temporary == replace(cover, until=later)
    assert triggers == [Trigger.TEMPORARY]  # not drawn again
    assert not frame.extend_temporary("other", later)


def test_extend_temporary_of_others_or_ended(frame: Frame) -> None:
    now = datetime.now().astimezone()
    later = now + timedelta(minutes=30)
    assert not frame.extend_temporary("spotify", later)  # nothing shown
    frame.show_temporary(message(now + timedelta(minutes=5)))
    assert not frame.extend_temporary("spotify", later)  # a message of a user
    frame.show_temporary(
        Content(Kind.IMAGE, now - timedelta(seconds=1), owner="spotify")
    )
    assert not frame.extend_temporary("spotify", later)  # resumed / over


def test_release_without_temporary_content(
    frame: Frame, triggers: list[Request]
) -> None:
    frame.show_temporary(message(NOON))  # ended long ago

    frame.release()

    assert frame.temporary == message(NOON)


def test_shown_file(photos: Frame, tmp_path: Path) -> None:
    folder = tmp_path / "convert"
    now = datetime.now().astimezone()
    assert photos.shown_file() is None
    assert photos.temporary_picture() is None
    (folder / "photo.bmp").write_bytes(b"BMP")
    assert photos.shown_file() == folder / "photo.bmp"

    photos.show_temporary(message(now + timedelta(hours=1)))
    assert photos.shown_file() == folder / "photo.bmp"  # not made yet
    (folder / "temporary_photo.bmp").write_bytes(b"BMP")
    assert photos.temporary_picture() == folder / "temporary_photo.bmp"
    assert photos.shown_file() == folder / "temporary_photo.bmp"
    assert photos.shown_file(now + timedelta(hours=2)) == folder / "photo.bmp"


def test_clean_photo(photos: Frame, tmp_path: Path) -> None:
    assert not photos.clean_photo()

    (tmp_path / "convert" / "clean_photo.bmp").write_bytes(b"BMP")

    assert photos.clean_photo()


def test_temporary_commands_are_there(frame: Frame) -> None:
    names = [command.name for command in frame.commands]

    # right after Hold Photo: on the Tools page under its button
    assert names.index("message") == names.index("hold") + 1
    assert names.index("image") == names.index("hold") + 2


# ------------------------------------------------------------------- uploads


def test_upload_shown_at_once(frame: Frame, triggers: list[Request]) -> None:
    added = frame.upload(b"JPEG", "jpg", Options(), sender="Bob")

    assert added == Added(1, at_once=True)
    assert triggers == [Trigger.NEXT_PHOTO]
    assert frame.uploads.waiting()[0].sender == "Bob"


def test_upload_waits(frame: Frame, triggers: list[Request]) -> None:
    frame.upload(b"1", "jpg", Options())
    triggers.clear()

    added = frame.upload(b"2", "jpg", Options(), group="a1")

    assert added == Added(2, at_once=False)
    assert triggers == []


def test_schedule_next_at_the_end_of_an_upload(make_frame: MakeFrame) -> None:
    frame = make_frame(slide_interval="600")
    frame.timetable.changed = NOON
    frame.uploads.add(b"1", "jpg", Options("30m"))
    frame.uploads.take(NOON)

    frame.schedule_next(NOON)

    assert frame.next_update == NOON + timedelta(minutes=30)


def test_schedule_next_upload_on_hold(make_frame: MakeFrame) -> None:
    frame = make_frame(slide_interval="600")
    frame.timetable.changed = NOON
    frame.timetable.hold(NOON + timedelta(hours=3))
    frame.uploads.add(b"1", "jpg", Options("30m"))
    frame.uploads.take(NOON)

    frame.schedule_next(NOON)

    assert frame.next_update == NOON + timedelta(hours=3)  # the hold, not 30m


def test_schedule_next_upload_of_the_usual_time(make_frame: MakeFrame) -> None:
    frame = make_frame(slide_interval="600")
    frame.timetable.changed = NOON
    frame.uploads.add(b"1", "jpg", Options())
    frame.uploads.take(NOON)

    frame.schedule_next(NOON)

    assert frame.next_update == NOON + timedelta(minutes=10)


def test_photo_caption(frame: Frame, tmp_path: Path) -> None:
    info = PhotoInfo(datetime(2019, 7, 1), "Kraków", "Rynek", source="Local folder")
    info.write(info_file(tmp_path / "photo.bmp"))

    assert frame.photo_caption() == "Rynek\n1 July 2019 · Kraków\nLocal folder"


def test_photo_caption_without_info(frame: Frame) -> None:
    assert frame.photo_caption() == ""
