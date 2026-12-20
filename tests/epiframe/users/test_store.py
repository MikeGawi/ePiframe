import gc
import sqlite3
import warnings
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from epiframe.users.model import User
from epiframe.users.store import (
    PASSWORD_METHOD,
    UserError,
    Users,
    hash_key,
)
from epiframe.web.extensions import Level
from tests.epiframe.users.conftest import FAST_METHOD, LEGACY_PASSWORDS


def rows(
    database: Path, query: str, parameters: tuple[object, ...] = ()
) -> list[tuple[object, ...]]:
    with sqlite3.connect(database) as db:
        result = db.execute(query, parameters).fetchall()
    db.close()
    return result


def test_new_database_has_the_1x_schema(users: Users, database: Path) -> None:
    schema = {
        str(name): str(sql)
        for name, sql in rows(database, "SELECT name, sql FROM sqlite_master")
    }

    # the 1.x table with the level column of 2.2 added
    assert schema["users"] == (
        "CREATE TABLE users (id INTEGER PRIMARY KEY ASC, username text, hash text,"
        " api text, level text, used text)"
    )
    assert "FOREIGN KEY(userid) REFERENCES users(id)" in schema["salts"]
    assert not users.login_needed()
    assert users.all() == []


def test_missing_folder_is_created(tmp_path: Path) -> None:
    database = tmp_path / "misc" / "users.db"  # a new frame folder: no misc/

    Users(database, FAST_METHOD)

    assert database.is_file()


def test_add_and_find(users: Users) -> None:
    user = users.add("alice", "secret")

    assert user.id == 1
    assert user.username == "alice"
    assert user.password_hash.startswith(f"{FAST_METHOD}$")
    assert "secret" not in user.password_hash
    assert not user.has_key
    assert users.login_needed()
    assert [u.username for u in users.all()] == ["alice"]
    assert users.by_username("alice") == user


def test_new_key(users: Users, database: Path) -> None:
    users.add("alice", "secret")
    old = users.new_key("alice")
    users.mark_used(users.by_api_key(old))  # type: ignore[arg-type]

    key = users.new_key("alice")

    assert len(key) == 32
    assert users.by_api_key(old) is None
    user = users.by_api_key(key)
    assert user is not None
    assert (user.username, user.has_key, user.key_used) == ("alice", True, None)
    # only the hash is stored, and the hash is no key
    assert rows(database, "SELECT api FROM users") == [(hash_key(key),)]
    assert key.encode() not in database.read_bytes()
    assert users.by_api_key(hash_key(key)) is None


def test_revoke_key(users: Users) -> None:
    users.add("alice", "secret")
    key = users.new_key("alice")

    users.revoke_key("alice")

    assert users.by_api_key(key) is None
    assert not users.authenticate("alice", "secret").has_key
    with pytest.raises(UserError, match="doesn't exist"):
        users.new_key("bob")


def test_last_use_of_a_key(users: Users, database: Path) -> None:
    users.add("alice", "secret")
    noon = datetime(2026, 12, 20, 12)

    def use(now: datetime) -> datetime | None:
        users.mark_used(users.by_username("alice"), now)  # type: ignore[arg-type]
        return users.by_username("alice").key_used  # type: ignore[union-attr]

    assert use(noon) == noon
    assert use(noon + timedelta(minutes=59)) == noon  # not written each time
    assert use(noon + timedelta(hours=1)) == noon + timedelta(hours=1)
    # the clock was wrong (no network at the start)
    assert use(noon - timedelta(days=9)) == noon - timedelta(days=9)
    with sqlite3.connect(database) as db:
        db.execute("UPDATE users SET used = 'x'")
    db.close()
    assert users.by_username("alice").key_used is None  # type: ignore[union-attr]


def test_last_use_of_a_file_that_cant_be_written(users: Users, database: Path) -> None:
    user = users.add("alice", "secret")
    with sqlite3.connect(database) as db:
        db.execute("DROP TABLE users")
    db.close()

    users.mark_used(user)  # no error


def test_set_password(users: Users) -> None:
    users.add("alice", "secret")

    users.set_password("alice", "new")

    assert users.authenticate("alice", "new")
    with pytest.raises(UserError, match="doesn't exist"):
        users.set_password("bob", "new")


def test_unknown_user(users: Users) -> None:
    users.add("alice", "secret")

    assert users.by_username("bob") is None
    assert users.by_api_key("nope") is None
    assert users.by_api_key("") is None


@pytest.mark.parametrize(
    "injection",
    ["' OR '1'='1", "x' OR 1=1 --", '" OR ""="', "%", "_" * 32],
)
def test_sql_injection_finds_nobody(users: Users, injection: str) -> None:
    # 1.x built the SQL from strings: "?api_key=' OR '1'='1" logged in
    users.add("alice", "secret")

    assert users.by_api_key(injection) is None
    assert users.by_username(injection) is None
    with pytest.raises(UserError, match="doesn't exist"):
        users.authenticate(injection, "secret")


def test_odd_usernames_are_stored_as_they_are(users: Users) -> None:
    name = "o'brien\"; DROP TABLE users; --"

    users.add(name, "pw")

    assert users.authenticate(name, "pw").username == name
    assert len(users.all()) == 1


def test_add_existing_or_empty(users: Users) -> None:
    users.add("alice", "secret")

    with pytest.raises(UserError, match="already exists"):
        users.add("alice", "other")
    with pytest.raises(UserError, match="can't be empty"):
        users.add("", "pw")


def test_authenticate(users: Users) -> None:
    users.add("alice", "secret")

    assert users.authenticate("alice", "secret").username == "alice"
    with pytest.raises(UserError, match="Wrong password"):
        users.authenticate("alice", "Secret")
    with pytest.raises(UserError, match="doesn't exist"):
        users.authenticate("bob", "secret")


def test_empty_password(users: Users) -> None:
    users.add("kiosk", "")

    assert users.authenticate("kiosk", "").username == "kiosk"
    with pytest.raises(UserError):
        users.authenticate("kiosk", " ")


def test_change_password(users: Users) -> None:
    users.add("alice", "secret")

    users.change_password("alice", "secret", "new")

    assert users.authenticate("alice", "new")
    with pytest.raises(UserError, match="Wrong password"):
        users.authenticate("alice", "secret")
    with pytest.raises(UserError, match="Wrong password"):
        users.change_password("alice", "secret", "x")
    with pytest.raises(UserError, match="doesn't exist"):
        users.change_password("bob", "secret", "x")


def test_delete(users: Users) -> None:
    users.add("alice", "secret")
    users.add("bob", "pw")

    users.delete("alice")

    assert [u.username for u in users.all()] == ["bob"]
    with pytest.raises(UserError, match="doesn't exist"):
        users.delete("alice")


def test_default_method_is_scrypt(database: Path) -> None:
    user = Users(database).add("alice", "secret")

    assert PASSWORD_METHOD.startswith("scrypt:")
    assert user.password_hash.startswith(f"{PASSWORD_METHOD}$")


def test_outdated_scrypt_parameters_are_upgraded(database: Path) -> None:
    Users(database, method="scrypt:2048:8:1").add("alice", "secret")
    users = Users(database, method=FAST_METHOD)

    with pytest.raises(UserError, match="Wrong password"):
        users.authenticate("alice", "wrong")
    user = users.authenticate("alice", "secret")

    assert user.password_hash.startswith(f"{FAST_METHOD}$")


def test_pbkdf2_hash_is_accepted(users: Users, database: Path) -> None:
    users.add("alice", "x")
    pbkdf2 = generate_password_hash("secret", method="pbkdf2:sha256:1000")
    with sqlite3.connect(database) as db:
        db.execute("UPDATE users SET hash = ?", (pbkdf2,))
    db.close()

    assert users.authenticate("alice", "secret").password_hash.startswith(FAST_METHOD)


# ------------------------------------------------------------- 1.x users.db


@pytest.mark.parametrize(("username", "password"), LEGACY_PASSWORDS.items())
def test_1x_passwords_work_and_are_rehashed(
    legacy_database: Path, username: str, password: str
) -> None:
    users = Users(legacy_database, method=FAST_METHOD)

    user = users.authenticate(username, password)

    assert user.password_hash.startswith(f"{FAST_METHOD}$")
    assert (
        rows(legacy_database, "SELECT salt FROM salts WHERE userid = ?", (user.id,))
        == []
    )
    # the API key and the id stay
    assert user.id == {"alice": 1, "bob": 2, "carol": 3}[username]
    assert user.has_key
    # works again with the new hash
    assert users.authenticate(username, password) == user


def test_1x_wrong_password_keeps_the_old_hash(legacy_database: Path) -> None:
    users = Users(legacy_database, method=FAST_METHOD)
    before = rows(legacy_database, "SELECT * FROM users ORDER BY id")

    with pytest.raises(UserError, match="Wrong password"):
        users.authenticate("alice", "wrong")
    with pytest.raises(UserError, match="Wrong password"):
        users.authenticate("carol", "p@ss w0rd")  # the old password of carol

    assert rows(legacy_database, "SELECT * FROM users ORDER BY id") == before
    assert len(rows(legacy_database, "SELECT * FROM salts")) == 3


def test_1x_hash_without_salt_is_rejected(legacy_database: Path) -> None:
    with sqlite3.connect(legacy_database) as db:
        db.execute("DELETE FROM salts WHERE userid = 1")
    db.close()

    with pytest.raises(UserError, match="Wrong password"):
        Users(legacy_database, method=FAST_METHOD).authenticate("alice", "secret")


def test_1x_api_keys_work(legacy_database: Path) -> None:
    users = Users(legacy_database, method=FAST_METHOD)

    user = users.by_api_key("aaaa1111bbbb2222cccc3333dddd4444")

    assert user == User(1, "alice", "1ff3bc398c2ac5cbc6c57b35a587d37f")
    assert users.login_needed()
    # only the hashes are left in the file, also after the next start
    assert b"aaaa1111bbbb2222cccc3333dddd4444" not in legacy_database.read_bytes()
    assert Users(legacy_database).by_api_key("aaaa1111bbbb2222cccc3333dddd4444")


def test_1x_users_are_admins(legacy_database: Path) -> None:
    users = Users(legacy_database, method=FAST_METHOD)

    assert {user.level for user in users.all()} == {Level.ADMIN}
    assert rows(legacy_database, "SELECT level FROM users") == [(None,)] * 3


def test_levels(users: Users, database: Path) -> None:
    users.add("kitchen", "", Level.VIEWER)
    users.set_level("kitchen", Level.CONTROL)
    with pytest.raises(UserError, match="User doesn't exist!"):
        users.set_level("nobody", Level.VIEWER)

    assert users.by_username("kitchen").level is Level.CONTROL  # type: ignore[union-attr]
    assert rows(database, "SELECT level FROM users") == [("control",)]


def test_unknown_level_is_admin(users: Users, database: Path) -> None:
    users.add("alice", "")
    with sqlite3.connect(database) as db:
        db.execute("UPDATE users SET level = 'root'")
    db.close()

    assert users.by_username("alice").level is Level.ADMIN  # type: ignore[union-attr]


def test_1x_delete_removes_the_salt(legacy_database: Path) -> None:
    Users(legacy_database, method=FAST_METHOD).delete("bob")

    assert rows(legacy_database, "SELECT userid FROM salts ORDER BY id") == [(1,), (3,)]


def test_oldest_1x_schema_without_api_keys(database: Path) -> None:
    with sqlite3.connect(database) as db:
        db.execute(
            "CREATE TABLE users (id INTEGER PRIMARY KEY ASC, username text, hash text)"
        )
        db.execute("INSERT INTO users (username, hash) VALUES ('old', 'x')")
    db.close()

    users = Users(database, method=FAST_METHOD)

    user = users.by_username("old")
    assert user is not None
    assert not user.has_key
    assert "salts" in {
        row[0] for row in rows(database, "SELECT name FROM sqlite_master")
    }


def test_users_without_a_key(legacy_database: Path) -> None:
    with sqlite3.connect(legacy_database) as db:
        db.execute("UPDATE users SET api = NULL WHERE id = 1")
        db.execute("UPDATE users SET api = '' WHERE id = 2")
    db.close()

    users = Users(legacy_database, method=FAST_METHOD)

    assert [user.has_key for user in users.all()] == [False, False, True]


def test_connections_are_closed(database: Path) -> None:
    # 1.x kept one connection open forever: "unclosed database" ResourceWarning
    # (emitted by Python 3.13+ when a connection is garbage collected open);
    # collect first: garbage left by other tests must not be counted here
    gc.collect()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        users = Users(database, method=FAST_METHOD)
        users.add("alice", "secret")
        users.authenticate("alice", "secret")
        users.delete("alice")
        del users
        gc.collect()

    assert not [w for w in caught if issubclass(w.category, ResourceWarning)]
