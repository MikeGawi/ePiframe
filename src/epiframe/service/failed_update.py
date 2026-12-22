"""An update that failed and went back to the version before it.

``install.sh --update`` (also of the DEB package) watches the service after an
update; when it doesn't start or keep running, the installer goes back to the
version before it, with the settings and databases saved before the update, and
leaves ``paths.FAILED_UPDATE_FILE`` (the failed version, the one that runs and
the log of the update). The service tells about it once, at its next start: in
its log and as a notification.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from epiframe.config import paths
from epiframe.core.logs import get_logger

log = get_logger("service")


@dataclass(frozen=True)
class FailedUpdate:
    failed: str  # the version that didn't work
    version: str  # the one that runs again
    log: str  # the log of the update

    def text(self) -> str:
        return (
            f"the update to ePiframe {self.failed} failed, {self.version} runs"
            f" again with the settings of before the update (log: {self.log})"
        )

    def sentence(self) -> str:
        """:meth:`text` as a sentence of the log."""
        return f"T{self.text()[1:]}."


def take() -> FailedUpdate | None:
    """The failed update left by the installer, once (the file is removed)."""
    path = Path(paths.FAILED_UPDATE_FILE)
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        data = {}
        log.warning(f"Can't read {path}: {error}")
    path.unlink(missing_ok=True)
    if not isinstance(data, dict):
        data = {}
    names = ("failed", "version", "log")
    return FailedUpdate(*(str(data.get(name, "?")) for name in names))
