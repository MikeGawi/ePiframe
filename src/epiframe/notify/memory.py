"""What the notifications remember over a restart (``paths.NOTIFY_FILE``)."""

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from epiframe.config import paths
from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger

log = get_logger("notify")


@dataclass
class Memory:
    version: str = ""  # the last announced ePiframe release
    digest: str = ""  # the day of the last daily summary (ISO)
    photos: int = 0  # photos shown since then
    library: int | None = None  # photos in the library then

    @classmethod
    def load(cls) -> "Memory":
        """A missing or damaged file: nothing is remembered."""
        memory = cls()
        try:
            data = json.loads(Path(paths.NOTIFY_FILE).read_text())
            found = cls(**{item.name: data[item.name] for item in fields(cls)})
            found.photos = int(found.photos)
        except (OSError, ValueError, KeyError, TypeError):
            return memory
        return found

    def save(self) -> None:
        path = Path(paths.NOTIFY_FILE)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_text_atomic(path, json.dumps(asdict(self)) + "\n")
        except OSError as error:  # e.g. a read-only data folder: nothing breaks
            log.warning(f"Can't save the state of the notifications: {error}")
