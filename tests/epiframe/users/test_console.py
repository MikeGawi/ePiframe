import logging
from pathlib import Path

import pytest

from epiframe.users.console import USERS_ACTIONS_TAG, UsersConsole
from epiframe.users.store import Users
from epiframe.web.extensions import Level
from tests.epiframe.users.conftest import FAST_METHOD, LEGACY_PASSWORDS
from tests.helpers.console import Answer, Console

ENTER = ""  # "Press Enter to continue..."
DEFAULT = ""  # the default level
EXIT = "7"
SHOWN_ONCE = "Copy the key now: it can't be shown again."


def run(users: Users, *answers: Answer) -> Console:
    console = Console(*answers)
    code = UsersConsole(users, console.ask, console.ask, console.say).run()
    assert code == 0
    return console


@pytest.fixture
def alice(users: Users) -> Users:
    users.add("alice", "secret")
    return users


def test_menu_and_exit(users: Users) -> None:
    console = run(users, EXIT)

    assert "<NO USERS!>" in console.lines
    assert "6. Change user level" in console.lines
    assert "7. Exit" in console.lines
    assert console.prompts == ["Enter your choice [1-7]: "]
    assert console.lines[-1] == "Exiting..."


@pytest.mark.parametrize("choice", ["0", "8", "x", ""])
def test_wrong_selection(users: Users, choice: str) -> None:
    console = run(users, choice, EXIT)

    assert "Wrong selection. Try again..." in console.lines


@pytest.mark.parametrize("stop", [EOFError(), KeyboardInterrupt()])
def test_ctrl_c_or_end_of_input(alice: Users, stop: BaseException) -> None:
    # in the middle of adding a user: nothing is saved
    console = run(alice, "1", "bob", stop)

    assert console.lines[-1] == "Exiting..."
    assert alice.by_username("bob") is None


def test_add_user(users: Users, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")

    console = run(
        users, "1", "bob", "pw", "typo", "pw", "pw", "boss", DEFAULT, ENTER, EXIT
    )

    assert "----- Adding new user -----" in console.lines
    assert "Passwords are not the same!" in console.lines
    assert "Wrong level 'boss', use one of: viewer, control, admin" in console.lines
    assert "USER ADDED SUCCESSFULLY!" in console.lines
    assert users.authenticate("bob", "pw").level is Level.ADMIN
    assert f"{USERS_ACTIONS_TAG}User bob added (admin)!" in caplog.text
    assert "Level [viewer/control/admin, default admin]: " in console.prompts
    # the next menu lists the user with the level
    assert console.lines.count("bob (admin)") == 1


def test_add_user_with_a_level(users: Users) -> None:
    run(users, "1", "kitchen", "", "", "Viewer", ENTER, EXIT)

    assert users.authenticate("kitchen", "").level is Level.VIEWER


def test_change_level(alice: Users, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")

    console = run(alice, "6", "nobody", "alice", "control", ENTER, EXIT)

    assert "----- Changing user level -----" in console.lines
    assert "User doesn't exist!" in console.lines
    assert "LEVEL CHANGED SUCCESSFULLY!" in console.lines
    assert alice.by_username("alice").level is Level.CONTROL  # type: ignore[union-attr]
    assert f"{USERS_ACTIONS_TAG}User alice level changed to control!" in caplog.text
    assert "alice (control)" in console.lines


def test_change_level_keeps_the_current_one(alice: Users) -> None:
    alice.set_level("alice", Level.VIEWER)

    console = run(alice, "6", "alice", DEFAULT, ENTER, EXIT)

    assert "Level [viewer/control/admin, default viewer]: " in console.prompts
    assert alice.by_username("alice").level is Level.VIEWER  # type: ignore[union-attr]


def test_add_user_with_empty_password(users: Users) -> None:
    run(users, "1", "kiosk", "", "", DEFAULT, ENTER, EXIT)

    assert users.authenticate("kiosk", "")


def test_add_existing_or_empty_username(alice: Users) -> None:
    console = run(alice, "1", "alice", "", "bob", "", "", DEFAULT, ENTER, EXIT)

    assert "User already exists!" in console.lines
    assert "Username can't be empty!" in console.lines
    assert alice.by_username("bob")


def test_delete_user(alice: Users, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")

    console = run(alice, "2", "nobody", "alice", "maybe", "y", ENTER, EXIT)

    assert "User doesn't exist!" in console.lines
    assert "Please respond with 'yes' or 'no' (or 'y' or 'n')" in console.lines
    assert "USER DELETED SUCCESSFULLY!" in console.lines
    assert alice.all() == []
    assert f"{USERS_ACTIONS_TAG}User alice deleted!" in caplog.text


@pytest.mark.parametrize("answer", ["n", "No", ""])
def test_delete_user_cancelled(alice: Users, answer: str) -> None:
    console = run(alice, "2", "alice", answer, ENTER, EXIT)

    assert "USER WAS NOT DELETED" in console.lines
    assert alice.by_username("alice")


def test_change_password(alice: Users, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")

    console = run(alice, "3", "alice", "wrong", "secret", "new", "new", ENTER, EXIT)

    assert "Wrong password!" in console.lines
    assert "PASSWORD CHANGED SUCCESSFULLY!" in console.lines
    assert alice.authenticate("alice", "new")
    assert f"{USERS_ACTIONS_TAG}User alice password changed!" in caplog.text
    assert "Confirm new password [empty possible]: " in console.prompts


def test_new_api_key(alice: Users, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")

    console = run(alice, "4", "alice", "secret", ENTER, EXIT)

    key = console.lines[-1 - console.lines[::-1].index(SHOWN_ONCE) + 1]
    key = key.removeprefix("USER alice API KEY: ")
    assert alice.by_api_key(key)
    assert key not in caplog.text
    assert f"{USERS_ACTIONS_TAG}User alice got a new API key!" in caplog.text


@pytest.mark.parametrize(("answer", "changed"), [("y", True), ("", False)])
def test_new_api_key_replaces_the_old_one(
    alice: Users, answer: str, changed: bool
) -> None:
    old = alice.new_key("alice")

    console = run(alice, "4", "alice", "secret", answer, ENTER, EXIT)

    assert (alice.by_api_key(old) is None) is changed
    assert ("THE KEY WAS NOT CHANGED" in console.lines) is not changed


def test_test_password(alice: Users) -> None:
    console = run(alice, "5", "alice", "nope", "secret", ENTER, EXIT)

    assert "Wrong password!" in console.lines
    assert "YOU HAVE LOGGED IN SUCCESSFULLY!" in console.lines


def test_1x_user_logs_in(legacy_database: Path) -> None:
    users = Users(legacy_database, method=FAST_METHOD)

    console = run(users, "5", "alice", LEGACY_PASSWORDS["alice"], ENTER, EXIT)

    assert "YOU HAVE LOGGED IN SUCCESSFULLY!" in console.lines
    assert users.by_username("alice").password_hash.startswith(FAST_METHOD)  # type: ignore[union-attr]
