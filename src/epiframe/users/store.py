"""Users stored in SQLite (``users.db``, compatible with 1.x files).

Passwords are hashed with scrypt (Werkzeug's ``generate_password_hash``, salt and
parameters in the hash string). 1.x stored ``md5(password + salt)`` with the
salt in the ``salts`` table; such a hash is still accepted and replaced by a
scrypt hash on the first successful login (also when :data:`PASSWORD_METHOD`
changes). Every query is parameterized (1.x built SQL from strings).

The level of a user (``viewer``, ``control``, ``admin``; ePiframe 2.2) is kept
in the ``level`` column added to the 1.x table; users without one (all users
of older files) are admins, as they were.

The API keys (one per user at most) are stored as SHA-256 hashes (ePiframe 2.5):
a key is shown only when it is made. The keys are long and random, so a fast hash
is enough. The plain keys of older files are replaced by their hashes and keep
working. ``used`` is when the key was used last.

A connection is opened per operation: the WebUI calls from several threads, and
the file is small.
"""

import hashlib
import hmac
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timedelta
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from epiframe.users.model import User
from epiframe.web.extensions import Level

# Werkzeug's default; about 60 ms on a desktop, measure on a Pi Zero
PASSWORD_METHOD = "scrypt:32768:8:1"  # noqa: S105 - not a password
API_KEY_BYTES = 16  # 32 hex characters, as 1.x
KEY_HASH = "sha256$"  # how a hashed key begins in the ``api`` column
USED_STEP = timedelta(hours=1)  # the last use is saved this often (the SD card)

# the 1.x schema (kept, so 1.x files need no migration)
CREATE_USERS = (
    "CREATE TABLE users (id INTEGER PRIMARY KEY ASC, username text, hash text,"
    " api text)"
)
CREATE_SALTS = (
    "CREATE TABLE salts (id INTEGER PRIMARY KEY ASC, userid INTEGER, salt text,"
    " FOREIGN KEY(userid) REFERENCES users(id))"
)
COLUMNS = "id, username, hash, api, level, used"
# columns of later versions, added to older files
ADDED = ("api", "level", "used")


class UserError(Exception):
    """A user operation failed (unknown user, wrong password, ...)."""


def new_api_key() -> str:
    return secrets.token_hex(API_KEY_BYTES)


def hash_key(api_key: str) -> str:
    return KEY_HASH + hashlib.sha256(api_key.encode()).hexdigest()


def _legacy_match(password: str, salt: str, stored: str) -> bool:
    # 1.x: md5(password + salt), hex
    digest = hashlib.md5((password + salt).encode(), usedforsecurity=False)
    return hmac.compare_digest(digest.hexdigest(), stored)


def _names(db: sqlite3.Connection, query: str, column: int) -> set[str]:
    return {row[column] for row in db.execute(query)}


def _level(text: str | None) -> Level:
    """The stored level; none (older files) or an unknown one: admin."""
    try:
        return Level.of(text) if text else Level.ADMIN
    except ValueError:
        return Level.ADMIN


def _time(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def _row_to_user(row: tuple[int, str, str, str | None, str | None, str | None]) -> User:
    identifier, username, password_hash, api_key, level, used = row
    return User(
        identifier,
        username,
        password_hash or "",
        _level(level),
        bool(api_key),
        _time(used),
    )


class Users:
    """The users of the WebUI (``path`` = ``users.db``)."""

    def __init__(self, path: Path | str, method: str = PASSWORD_METHOD):
        self._path = Path(path)
        self._method = method
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            self._create_schema(db)
            hashed = self._hash_keys(db)
        if hashed:
            self._vacuum()

    @property
    def path(self) -> Path:
        return self._path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """A connection with one transaction (committed on success), then closed."""
        with closing(sqlite3.connect(self._path)) as db, db:
            yield db

    @staticmethod
    def _create_schema(db: sqlite3.Connection) -> None:
        tables = _names(db, "SELECT name FROM sqlite_master", 0)
        if "users" not in tables:
            db.execute(CREATE_USERS)
        if "salts" not in tables:
            db.execute(CREATE_SALTS)
        columns = _names(db, "PRAGMA table_info(users)", 1)
        for column in ADDED:
            if column not in columns:
                db.execute(f"ALTER TABLE users ADD COLUMN {column} text")

    @staticmethod
    def _hash_keys(db: sqlite3.Connection) -> bool:
        """Replace the plain keys of older versions; whether there were any."""
        plain = db.execute(
            "SELECT id, api FROM users WHERE api != '' AND substr(api, 1, ?) != ?",
            (len(KEY_HASH), KEY_HASH),
        ).fetchall()
        for identifier, api_key in plain:
            db.execute(
                "UPDATE users SET api = ? WHERE id = ?", (hash_key(api_key), identifier)
            )
        return bool(plain)

    def _vacuum(self) -> None:
        """Write the file anew: the replaced keys stay in its free space else."""
        with closing(sqlite3.connect(self._path)) as db:
            db.execute("VACUUM")

    def _one(self, column: str, value: str) -> User | None:
        with self._connect() as db:
            row = db.execute(
                f"SELECT {COLUMNS} FROM users WHERE {column} = ? ORDER BY id",  # noqa: S608 - fixed column names
                (value,),
            ).fetchone()
        return _row_to_user(row) if row else None

    def all(self) -> list[User]:
        with self._connect() as db:
            rows = db.execute(f"SELECT {COLUMNS} FROM users ORDER BY id").fetchall()  # noqa: S608
        return [_row_to_user(row) for row in rows]

    def by_username(self, username: str) -> User | None:
        return self._one("username", username)

    def by_api_key(self, api_key: str) -> User | None:
        return self._one("api", hash_key(api_key)) if api_key else None

    def new_key(self, username: str) -> str:
        """Make the API key of the user (the one before stops working) and
        return it: it can't be read later."""
        api_key = new_api_key()
        self._set_key(username, hash_key(api_key))
        return api_key

    def revoke_key(self, username: str) -> None:
        self._set_key(username, None)

    def _set_key(self, username: str, stored: str | None) -> None:
        user = self._existing(username)
        with self._connect() as db:
            db.execute(
                "UPDATE users SET api = ?, used = NULL WHERE id = ?", (stored, user.id)
            )

    def mark_used(self, user: User, now: datetime | None = None) -> None:
        """Remember that the key of ``user`` was used (once in
        :data:`USED_STEP`). A file that can't be written stops no request."""
        now = now or datetime.now()
        if user.key_used and abs(now - user.key_used) < USED_STEP:
            return
        with suppress(sqlite3.Error), self._connect() as db:
            db.execute(
                "UPDATE users SET used = ? WHERE id = ?",
                (now.isoformat(timespec="seconds"), user.id),
            )

    def login_needed(self) -> bool:
        """The WebUI asks for a login only when there are users (as 1.x)."""
        with self._connect() as db:
            return db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def add(self, username: str, password: str, level: Level = Level.ADMIN) -> User:
        """Add a user without an API key (an empty password is allowed, as 1.x)."""
        if not username:
            raise UserError("Username can't be empty!")
        if self.by_username(username):
            raise UserError("User already exists!")
        with self._connect() as db:
            db.execute(
                "INSERT INTO users (username, hash, level) VALUES (?, ?, ?)",
                (username, self._hash(password), level.text),
            )
        return self._existing(username)

    def set_level(self, username: str, level: Level) -> None:
        user = self._existing(username)
        with self._connect() as db:
            db.execute("UPDATE users SET level = ? WHERE id = ?", (level.text, user.id))

    def delete(self, username: str) -> None:
        user = self._existing(username)
        with self._connect() as db:
            db.execute("DELETE FROM salts WHERE userid = ?", (user.id,))
            db.execute("DELETE FROM users WHERE id = ?", (user.id,))

    def change_password(
        self, username: str, old_password: str, new_password: str
    ) -> None:
        user = self.authenticate(username, old_password)
        self._set_password(user, new_password)

    def set_password(self, username: str, password: str) -> None:
        """Set it without the old one (an admin, for a user who forgot it)."""
        self._set_password(self._existing(username), password)

    def authenticate(self, username: str, password: str) -> User:
        """Return the user if ``password`` is right, else raise :class:`UserError`."""
        user = self._existing(username)
        if self._is_current(user.password_hash):
            if not check_password_hash(user.password_hash, password):
                raise UserError("Wrong password!")
            return user
        if not self._legacy_check(user, password):
            raise UserError("Wrong password!")
        self._set_password(user, password)  # upgrade the 1.x / outdated hash
        return self._existing(username)

    def _existing(self, username: str) -> User:
        user = self.by_username(username)
        if user is None:
            raise UserError("User doesn't exist!")
        return user

    def _hash(self, password: str) -> str:
        return generate_password_hash(password, method=self._method)

    def _is_current(self, password_hash: str) -> bool:
        return password_hash.partition("$")[0] == self._method

    def _legacy_check(self, user: User, password: str) -> bool:
        if "$" in user.password_hash:  # Werkzeug hash with other parameters
            return check_password_hash(user.password_hash, password)
        with self._connect() as db:
            row = db.execute(
                "SELECT salt FROM salts WHERE userid = ? ORDER BY id", (user.id,)
            ).fetchone()
        return row is not None and _legacy_match(password, row[0], user.password_hash)

    def _set_password(self, user: User, password: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE users SET hash = ? WHERE id = ?",
                (self._hash(password), user.id),
            )
            db.execute("DELETE FROM salts WHERE userid = ?", (user.id,))
