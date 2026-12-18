import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from epiframe.config import paths
from epiframe.plugins import problems
from epiframe.plugins.problems import NOTIFY_AFTER, PluginState, ProblemStore

NOON = datetime(2026, 12, 15, 12, 0).astimezone()


@dataclass(frozen=True)
class FakePlugin:
    folder: str = "calendar"
    name: str = "Calendar"


class Clock:
    def __init__(self) -> None:
        self.now = NOON

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(problems, "_now", clock)
    return clock


@pytest.fixture
def store(clock: Clock) -> ProblemStore:
    return ProblemStore()


def test_default_path(store: ProblemStore) -> None:
    assert store.path == Path(paths.PLUGIN_PROBLEMS_FILE)


def test_nothing_reported(store: ProblemStore) -> None:
    assert store.read() == {}
    assert store.problems() == {}


def test_report_a_problem(store: ProblemStore, clock: Clock) -> None:
    store.report(FakePlugin(), "No connection")
    clock.now += timedelta(minutes=5)
    store.report(FakePlugin(), "Still no connection")  # goes on: the start stays

    assert store.problems() == {
        "calendar": PluginState("Calendar", "Still no connection", NOON)
    }


def test_success_ends_a_problem(store: ProblemStore, clock: Clock) -> None:
    store.report(FakePlugin(), "No connection")
    clock.now += timedelta(minutes=5)
    store.succeeded(FakePlugin())

    assert store.problems() == {}
    assert store.read() == {
        "calendar": PluginState("Calendar", success=NOON + timedelta(minutes=5))
    }


def test_a_new_problem_keeps_the_last_success(
    store: ProblemStore, clock: Clock
) -> None:
    store.succeeded(FakePlugin())
    clock.now += timedelta(hours=1)
    store.report(FakePlugin(), "Expired", notify_after=timedelta())

    state = store.read()["calendar"]
    assert (state.since, state.success) == (clock.now, NOON)
    assert state.notify_after == timedelta()


def test_core_success_ends_only_its_problems(store: ProblemStore) -> None:
    store.report(FakePlugin(), "Its own problem")
    store.succeeded(FakePlugin(), by_core=True)
    assert store.problems()["calendar"].problem == "Its own problem"

    store.report(FakePlugin(), "Refresh failed", by_core=True)
    store.succeeded(FakePlugin(), by_core=True)
    assert store.read() == {"calendar": PluginState("Calendar")}


def test_core_success_writes_nothing_without_its_problem(
    store: ProblemStore,
) -> None:
    store.succeeded(FakePlugin(), by_core=True)

    assert not store.path.exists()


def test_keep_forgets_other_plugins(store: ProblemStore) -> None:
    store.report(FakePlugin(), "x")
    store.report(FakePlugin("weather", "Weather"), "y")
    store.keep({"calendar", "spotify"})
    modified = store.path.stat().st_mtime_ns
    store.keep({"calendar"})  # nothing to forget: not written

    assert list(store.read()) == ["calendar"]
    assert store.path.stat().st_mtime_ns == modified


@pytest.mark.parametrize(
    "text",
    ["", "[]", "{", '{"a": 1}', '{"a": {}}', '{"a": {"name": "x", "since": "now"}}'],
)
def test_damaged_file(store: ProblemStore, text: str) -> None:
    store.path.write_text(text)

    assert store.read() == {}


def test_saved_as_json(store: ProblemStore) -> None:
    store.report(FakePlugin(), "x")

    assert json.loads(store.path.read_text()) == {
        "calendar": {
            "name": "Calendar",
            "problem": "x",
            "since": NOON.timestamp(),
            "notify_after": 3600.0,
            "by_core": False,
            "success": None,
        }
    }


def test_write_failure_is_logged(
    tmp_path: Path, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    store = ProblemStore(tmp_path / "missing" / "problems.json")

    store.report(FakePlugin(), "x")

    assert store.read() == {}
    assert "Can't save the problems of the plugins" in caplog.text


@pytest.mark.parametrize(
    ("state", "due"),
    [
        (PluginState("C"), False),
        (PluginState("C", "x"), False),  # no start: never
        (PluginState("C", "x", NOON - NOTIFY_AFTER), True),
        (PluginState("C", "x", NOON - timedelta(minutes=59)), False),
        (PluginState("C", "x", NOON, notify_after=timedelta()), True),
    ],
)
def test_due(state: PluginState, due: bool) -> None:
    assert state.due(NOON) is due


def test_now_has_a_time_zone() -> None:
    assert problems._now().tzinfo is not None
