"""Whether the first-run setup of the WebUI (*Setup*) is still to be done.

The installers leave the file ``paths.SETUP_FILE`` next to a new ``config.cfg``,
so frames installed before don't have it. It keeps the step of the setup; it goes
when the setup is finished or skipped, or a backup is restored.
"""

from pathlib import Path

from epiframe.config import paths
from epiframe.core.files import write_text_atomic


class FirstSetup:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path or paths.SETUP_FILE)

    @property
    def pending(self) -> bool:
        return self.path.is_file()

    @property
    def step(self) -> str:
        """The step to go on with (empty: the first one)."""
        return self.path.read_text().strip() if self.pending else ""

    def go(self, step: str) -> None:
        """Remember ``step`` (only while the setup is to be done)."""
        if self.pending and step != self.step:
            write_text_atomic(self.path, f"{step}\n")

    def finish(self) -> None:
        self.path.unlink(missing_ok=True)
