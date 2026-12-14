"""What the service knows about the health of the frame, for Home Assistant."""

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Health:
    """The internet connection (``None``: not checked yet) and the problems going
    on: what failed, with the reason."""

    online: bool | None = None
    problems: dict[str, str] = field(default_factory=dict)


HealthSource = Callable[[], Health]
