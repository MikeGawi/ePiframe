"""PID file of a running ePiframe process (``pid_file`` setting).

The file exists while a frame update runs: the WebUI and the Telegram bot show
"Busy" and a new update can find (and stop) a previous one that hangs. A process
killed with SIGKILL (or a power cut) leaves its file: :func:`holder_runs` tells
whether the file still means something.
"""

import os
from pathlib import Path

PROC_DIR = Path("/proc")
# how a command is started: the epiframe console script or python -m epiframe
COMMAND_NAMES = frozenset({"epiframe"})
# the commands that never hold the PID file: after a restart of the frame a left
# file may name their PID (the service's above all: it would look busy for good)
NOT_HOLDERS = frozenset({"service", "index", "prefetch", "convert"})


class PidFile:
    """PID file at ``path`` for the current process."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self.pid = os.getpid()

    def read(self) -> int | None:
        """Return the PID stored in the file, ``None`` if there is no valid one.

        A corrupted file is removed.
        """
        try:
            text = self.path.read_text()
        except OSError:
            return None
        try:
            return int(text.strip())
        except ValueError:
            self.remove()
            return None

    def write(self) -> None:
        """Store the PID of the current process."""
        self.path.write_text(str(self.pid))

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)


def is_epiframe(command: str) -> bool:
    """Whether the command line ``command`` runs the ``epiframe`` command."""
    names = {os.path.basename(word) for word in command.split()}
    return not names.isdisjoint(COMMAND_NAMES)


def holder_runs(path: str | os.PathLike[str], proc_dir: Path = PROC_DIR) -> bool:
    """Whether the process named by the PID file ``path`` runs and is a command
    that holds it (the PID of a killed one may belong to another program)."""
    try:
        pid = int(Path(path).read_text())
    except (OSError, ValueError):  # no file, or it is being written just now
        return False
    command = process_command(pid, proc_dir)
    if command is None or not is_epiframe(command):
        return False
    return NOT_HOLDERS.isdisjoint(command.split())


def process_command(pid: int, proc_dir: Path = PROC_DIR) -> str | None:
    """Return the command line of process ``pid`` (``None`` if it is not running).

    Arguments are separated by spaces (like ``ps -o cmd=``, which 1.x used).
    """
    try:
        raw = (proc_dir / str(pid) / "cmdline").read_bytes()
    except OSError:
        return None
    return raw.rstrip(b"\0").replace(b"\0", b" ").decode(errors="replace")
