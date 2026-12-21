"""A WebUI user (Flask-Login)."""

from dataclasses import dataclass
from datetime import datetime

from flask_login import UserMixin

from epiframe.web.extensions import Level


@dataclass(eq=False)
class User(UserMixin):  # type: ignore[misc]  # flask_login is untyped
    id: int
    username: str
    password_hash: str
    # what the user may do, in the WebUI and with the API key (2.2+)
    level: Level = Level.ADMIN
    has_key: bool = False  # the key itself isn't known: only its hash is stored
    key_used: datetime | None = None  # about (see Users.mark_used)

    def get_id(self) -> str:
        # Flask-Login keeps the username in the session (as 1.x)
        return self.username
