"""Runs an update (``epiframe prepare``, one photo change) for the service.

It runs as ``python -P -m epiframe`` (``-P``: the working directory is not on
the import path), so it doesn't depend on the working directory. The update
logs to stdout only (:data:`epiframe.core.logs.CONSOLE_ONLY_ENV`);
its output, including tracebacks on stderr, is copied line by line to the
service's log, so a single process writes (and rotates) the log file.

:meth:`Refresher.run` waits for the update: the service runs one at a time and
shows the prepared photo after it. An update that hangs (e.g. a stalled
download) is stopped after a time limit (the slide interval, as in 1.x, where
the next run stopped it) — first with SIGINT, so it cleans up (PID file), then
with SIGKILL. The update never drives the display, so stopping it can't
interrupt a refresh.

After a run that didn't end well :attr:`Refresher.problem` says why: the last
line of its output (the update logs its error last), or that it was stopped or
couldn't be started (the Telegram notifications show it).
:attr:`Refresher.times` are the times of the steps the update logged.
"""

import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence

from epiframe.core.logs import CONSOLE_ONLY_ENV, get_logger, log_line
from epiframe.update.times import read_times

MODULE = "epiframe"
STOP_GRACE = 10  # seconds after SIGINT until SIGKILL
OUTPUT_WAIT = 10  # seconds to wait for the last output lines
IDLE_POLL = 5  # seconds between the checks of a process without output

# the time a line of the log starts with (core.logs.LINE_FORMAT)
LINE_TIME = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d : ")

log = get_logger("service")


def line_message(line: str) -> str:
    """``line`` of the log without its time."""
    return LINE_TIME.sub("", line.strip(), count=1)


class Refresher:
    """Runs the update (or another ``epiframe`` command, ``name`` in the log)
    with ``python``."""

    def __init__(
        self,
        python: str = sys.executable,
        module: str = MODULE,
        name: str = "ePiframe update",
        environment: dict[str, str] | None = None,
    ) -> None:
        self.python = python
        self.module = module
        self.name = name
        self.environment = environment or {}  # added to the process's
        self._process: subprocess.Popen[str] | None = None
        self._last_output = 0.0
        self._last_line = ""
        self.problem = ""  # why the last run didn't end well
        self.times: dict[str, float] = {}  # seconds of the last run's steps

    def command(self, arguments: Sequence[str]) -> list[str]:
        return [self.python, "-P", "-m", self.module, *arguments]

    def run(
        self,
        arguments: Sequence[str] = (),
        timeout: float | None = None,
        *,
        idle: float | None = None,
        nice: int = 0,
    ) -> int | None:
        """Run the command with ``arguments`` and wait for it; return its exit
        code, ``None`` if it can't be started.

        It is stopped after ``timeout`` seconds, or after ``idle`` seconds
        without output (a long job that logs its progress); ``nice`` lowers its
        priority.
        """
        self.problem = self._last_line = ""
        self.times = {}
        process = self._start(arguments)
        if process is None:
            return None
        if nice:
            lower_priority(process.pid, nice)
        self._last_output = time.monotonic()
        output = threading.Thread(
            target=copy_output, args=(process, self._output_seen), daemon=True
        )
        output.start()
        try:
            code = self._wait(process, timeout, idle)
        finally:
            self._process = None
        output.join(OUTPUT_WAIT)
        if code:
            self._failed(code)
        return code

    def _failed(self, code: int) -> None:
        log.warning(f"{self.name} ended with exit code {code}")
        # stopped or the error the process logged last
        self.problem = (
            self.problem or line_message(self._last_line) or f"exit code {code}"
        )

    def _output_seen(self, line: str) -> None:
        self._last_output = time.monotonic()
        if line.strip():
            self._last_line = line
            self.times = read_times(line_message(line)) or self.times

    def stop(self) -> None:
        """Stop the running update (the service stops); safe from any thread."""
        process = self._process
        if process is not None and process.poll() is None:
            stop(process)

    def _start(self, arguments: Sequence[str]) -> subprocess.Popen[str] | None:
        try:
            self._process = subprocess.Popen(  # noqa: S603 - argument list, no shell
                self.command(arguments),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                env=os.environ
                | self.environment
                | {CONSOLE_ONLY_ENV: "1", "PYTHONUNBUFFERED": "1"},
            )
        except OSError as error:
            log.error(f"Can't start the {self.name}: {error}")
            self.problem = f"it can't be started: {error}"
            return None
        return self._process

    def _wait(
        self, process: subprocess.Popen[str], timeout: float | None, idle: float | None
    ) -> int:
        if idle is not None:
            return self._wait_for_progress(process, idle)
        try:
            return process.wait(timeout)
        except subprocess.TimeoutExpired:
            log.warning(
                f"{self.name} still running after {timeout:g} seconds: stopping it"
            )
            self.problem = f"it was stopped after {timeout:g} seconds"
            return stop(process)

    def _wait_for_progress(self, process: subprocess.Popen[str], idle: float) -> int:
        """Wait while the process writes output at least every ``idle`` seconds."""
        while True:
            try:
                return process.wait(min(IDLE_POLL, idle))
            except subprocess.TimeoutExpired:
                if time.monotonic() - self._last_output >= idle:
                    log.warning(
                        f"{self.name}: no progress for {idle:g} seconds, stopping it"
                    )
                    self.problem = (
                        f"it was stopped after {idle:g} seconds without progress"
                    )
                    return stop(process)


def stop(process: subprocess.Popen[str], grace: float = STOP_GRACE) -> int:
    """Stop ``process``: SIGINT (it cleans up), SIGKILL after ``grace`` seconds;
    return its exit code."""
    process.send_signal(signal.SIGINT)
    try:
        return process.wait(grace)
    except subprocess.TimeoutExpired:
        process.kill()
        return process.wait()


def lower_priority(pid: int, nice: int) -> None:
    """Make the process ``pid`` nicer (errors are only logged)."""
    try:
        os.setpriority(os.PRIO_PROCESS, pid, nice)
    except OSError as error:
        log.warning(f"Can't lower the priority of process {pid}: {error}")


def copy_output(
    process: subprocess.Popen[str], seen: Callable[[str], None] = lambda _line: None
) -> None:
    """Log the lines of ``process`` until its output ends (``seen`` is called
    for every line)."""
    if process.stdout is not None:
        with process.stdout:
            for line in process.stdout:
                seen(line)
                log_line(log, line.rstrip("\n"))
