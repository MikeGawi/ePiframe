import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from epiframe.core.logs import CONSOLE_ONLY_ENV
from epiframe.service import refresh
from epiframe.service.refresh import Refresher, copy_output, stop

SCRIPT = f"""
import os, sys, time
print("2026-11-25 12:00:00 : Getting next photo...")
print("console only:", os.environ.get("{CONSOLE_ONLY_ENV}"))
print("arguments:", sys.argv[1:])
print("Traceback (most recent call last):", file=sys.stderr)
for tick in range(int(os.environ.get("TICKS", "0"))):  # a long job logging progress
    time.sleep(0.1)
    print("tick", tick, flush=True)
try:
    time.sleep(float(os.environ.get("SLEEP", "0")))
except KeyboardInterrupt:
    print("cleaned up")
    sys.exit(130)
if os.environ.get("ERROR"):  # the update logs its error last
    print("2026-11-25 12:00:01 : " + os.environ["ERROR"])
    print("   ")
sys.exit(int(os.environ.get("EXIT_CODE", "0")))
"""

MODULE = "fake_update"


@pytest.fixture(autouse=True)
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The module ``MODULE`` (importable by the child process)."""
    path = tmp_path / f"{MODULE}.py"
    path.write_text(SCRIPT)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    return path


@pytest.fixture(autouse=True)
def info(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")


def messages(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records]


def test_defaults() -> None:
    refresher = Refresher()

    assert refresher.module == refresh.MODULE == "epiframe"
    assert refresher.python == sys.executable


def test_command() -> None:
    refresher = Refresher("python3")

    # -P: the working directory is not on the import path
    assert refresher.command(("prepare",)) == [
        "python3",
        "-P",
        "-m",
        "epiframe",
        "prepare",
    ]


def test_output_goes_to_the_log(caplog: pytest.LogCaptureFixture) -> None:
    refresher = Refresher(module=MODULE)
    code = refresher.run(["prepare"])

    assert code == 0
    assert refresher.problem == ""
    # all lines are logged before run returns
    assert messages(caplog) == [
        "2026-11-25 12:00:00 : Getting next photo...",
        "console only: 1",
        "arguments: ['prepare']",
        "Traceback (most recent call last):",
    ]
    assert {record.name for record in caplog.records} == {"epiframe.service"}


def test_times_of_the_last_run(script: Path) -> None:
    refresher = Refresher(module=MODULE)
    line = "2026-11-25 12:00:00 : Times: getting 2.1 s, conversion 7.3 s"
    script.write_text(f"print({line!r})\nprint('Done in 12 s')")

    refresher.run()
    assert refresher.times == {"getting": 2.1, "conversion": 7.3}

    script.write_text("print('Done in 1 s')")
    refresher.run()
    assert refresher.times == {}


def test_exit_code_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("EXIT_CODE", "3")

    refresher = Refresher(module=MODULE)
    assert refresher.run() == 3

    assert refresher.problem == "Traceback (most recent call last):"
    assert caplog.records[-1].levelno == logging.WARNING
    assert caplog.records[-1].getMessage() == "ePiframe update ended with exit code 3"


def test_hanging_update_is_stopped(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("SLEEP", "60")

    refresher = Refresher(module=MODULE)
    code = refresher.run(timeout=2)

    assert code == 130  # SIGINT: it could clean up
    assert refresher.problem == "it was stopped after 2 seconds"
    assert "ePiframe update still running after 2 seconds: stopping it" in messages(
        caplog
    )
    assert "cleaned up" in messages(caplog)


def test_stop_kills_after_the_grace_period() -> None:
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, time; signal.signal(signal.SIGINT, signal.SIG_IGN); "
            "print('ready', flush=True); time.sleep(60)",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    assert process.stdout.readline() == "ready\n"

    assert stop(process, grace=0.2) == -9
    process.stdout.close()


def test_stop_from_another_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLEEP", "60")
    refresher = Refresher(module=MODULE)
    codes: list[int | None] = []
    runner = threading.Thread(target=lambda: codes.append(refresher.run()))
    runner.start()
    deadline = time.monotonic() + 30
    while refresher._process is None:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    time.sleep(0.5)  # the child installs its SIGINT handler

    refresher.stop()
    runner.join(30)

    assert codes == [130]
    assert refresher._process is None


def test_stop_without_update() -> None:
    Refresher().stop()  # nothing to stop


def test_start_failure(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    refresher = Refresher(str(tmp_path / "no-python"))
    code = refresher.run()

    assert code is None
    assert "Can't start the ePiframe update: " in caplog.text
    assert refresher.problem.startswith("it can't be started: ")


def test_problem_is_the_last_logged_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ERROR", "No photos found")
    monkeypatch.setenv("EXIT_CODE", "1")
    refresher = Refresher(module=MODULE)

    assert refresher.run() == 1
    assert refresher.problem == "No photos found"  # without the time

    monkeypatch.setenv("EXIT_CODE", "0")
    refresher.run()
    assert refresher.problem == ""  # a new run starts clean


def test_problem_without_output() -> None:
    refresher = Refresher("false")  # exit code 1, no output

    assert refresher.run() == 1
    assert refresher.problem == "exit code 1"


def test_copy_output_without_pipe(caplog: pytest.LogCaptureFixture) -> None:
    process = subprocess.Popen(
        [sys.executable, "-c", "pass"], stdout=subprocess.DEVNULL, text=True
    )

    copy_output(process)

    assert process.wait() == 0
    assert caplog.records == []


# --------------------------------------------------- long jobs (background indexing)


@pytest.fixture
def fast_idle_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(refresh, "IDLE_POLL", 0.05)


@pytest.mark.usefixtures("fast_idle_checks")
def test_job_without_progress_is_stopped(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("SLEEP", "30")
    indexer = Refresher(module=MODULE, name="Background photo indexing")

    code = indexer.run(["index"], idle=0.3)

    assert code == 130  # SIGINT: it cleaned up
    assert indexer.problem == "it was stopped after 0.3 seconds without progress"
    assert "cleaned up" in messages(caplog)
    assert (
        "Background photo indexing: no progress for 0.3 seconds, stopping it"
        in messages(caplog)
    )
    assert "Background photo indexing ended with exit code 130" in messages(caplog)


@pytest.mark.usefixtures("fast_idle_checks")
def test_job_with_progress_runs_longer_than_idle(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("TICKS", "8")  # 0.8 s, a line every 0.1 s

    code = Refresher(module=MODULE).run(["index"], idle=0.5)

    assert code == 0
    assert "tick 7" in messages(caplog)


def test_job_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int, int]] = []
    monkeypatch.setattr(os, "setpriority", lambda *call: calls.append(call))

    assert Refresher(module=MODULE).run(["index"], nice=19) == 0

    assert len(calls) == 1
    which, _pid, nice = calls[0]
    assert (which, nice) == (os.PRIO_PROCESS, 19)


def test_job_priority_error_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def denied(*call: int) -> None:
        raise PermissionError("not allowed")

    monkeypatch.setattr(os, "setpriority", denied)

    assert Refresher(module=MODULE).run(["index"], nice=19) == 0
    assert any("Can't lower the priority of process" in m for m in messages(caplog))


def test_job_that_cant_start_is_named(caplog: pytest.LogCaptureFixture) -> None:
    indexer = Refresher("/missing/python", name="Background photo indexing")

    assert indexer.run(["index"]) is None
    assert messages(caplog)[0].startswith("Can't start the Background photo indexing: ")


def test_environment_of_the_process() -> None:
    refresher = Refresher(module=MODULE, environment={"EXIT_CODE": "3"})

    assert refresher.run(["prepare"]) == 3
