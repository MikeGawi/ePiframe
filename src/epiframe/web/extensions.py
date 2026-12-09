"""What the WebUI can be extended with (by ePiframe itself and by plugins).

Plain data, no Flask: the plugin base class refers to these types.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import IntEnum
from typing import Any


@dataclass(frozen=True)
class Route:
    """A REST API endpoint: ``rule`` under ``/api/`` served by ``view``.

    The view must be declared with :func:`epiframe.web.api.api` (login,
    validation and the OpenAPI document come from it); others are refused.
    """

    rule: str  # Flask rule, e.g. "/api/get_text/<text>"
    view: Callable[..., Any]
    methods: Sequence[str] = ("GET",)


class Level(IntEnum):
    """What a user (in the WebUI or with the API key) may do; higher levels
    include the lower ones. Commands, REST API endpoints, WebUI pages and menu
    entries name the level they need."""

    VIEWER = 1  # looks only (the photo, the status, the stats)
    CONTROL = 2  # changes the photo or the display
    ADMIN = 3  # settings, plugins, logs; restarts, reboots or powers off the frame

    @property
    def text(self) -> str:
        """The name in texts and files: viewer, control, admin."""
        return self.name.lower()

    @classmethod
    def of(cls, text: str) -> "Level":
        """The level named ``text`` (any case); raises ``ValueError``."""
        try:
            return cls[text.strip().upper()]
        except KeyError:
            names = ", ".join(level.text for level in cls)
            raise ValueError(f"Wrong level {text!r}, use one of: {names}") from None


@dataclass(frozen=True)
class Action:
    """A command of a plugin: a WebUI tool button, ``/api/action=<id>`` and, when
    ``id`` is a Telegram command name (lowercase letters, digits and ``_``, at
    most 32), a command of the Telegram bot."""

    id: str
    label: str
    run: Callable[[], object]
    icon: str  # Bootstrap icon classes, e.g. "bi bi-lightbulb"
    button: bool = True  # shown on the Tools page
    description: str = ""  # the bot's help and menu, get_commands (default: label)
    level: Level = Level.CONTROL  # what an API key needs to run it (ePiframe 2.2+)


@dataclass(frozen=True)
class MenuEntry:
    """A WebUI menu entry."""

    name: str
    url: str
    id: str
    icon: str
    level: Level = Level.VIEWER  # who sees it (ePiframe 2.2+)


@dataclass(frozen=True)
class Website:
    """WebUI pages of a plugin: a Flask ``Blueprint`` and its menu entries.

    The pages need the login like ePiframe's own and the user's ``level`` (the
    WebUI adds the check to the blueprint; its menu entries are shown only to
    users with that level). Templates can extend ``base.html`` (the page frame)
    or ``layout.html`` (the frame with jQuery, as 1.x plugin pages).
    """

    blueprint: Any  # flask.Blueprint (no Flask import here)
    menu: Sequence[MenuEntry] = ()
    level: Level = Level.ADMIN  # what its pages need (ePiframe 2.2+)
