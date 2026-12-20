"""Console management of the WebUI users (``epiframe users``).

Same menu as 1.x (plus the user level of 2.2); Ctrl+C or the end of the input
leave it cleanly.
"""

from epiframe.core.console import Ask, Say, read_secret
from epiframe.core.logs import get_logger
from epiframe.users.store import UserError, Users
from epiframe.web.extensions import Level

USERS_ACTIONS_TAG = "--------Users management: "
TITLES = (
    "Adding new user",
    "Deleting user",
    "Changing user password",
    "New user API key",
    "Testing user password",
    "Changing user level",
)
MENU = (
    "Add new user",
    "Delete user",
    "Change user password",
    "New user API key",
    "Test user password",
    "Change user level",
    "Exit",
)
EXIT = str(len(MENU))
ANSWERS = {"yes": True, "y": True, "ye": True, "no": False, "n": False}
LEVELS = (
    "Levels: viewer (looks only: the photo, the status, the stats), control (also\n"
    "changes the photo and the display), admin (everything: settings, plugins,\n"
    "logs, restart). They apply to the WebUI and to the API key of the user."
)

log = get_logger("users")


class UsersConsole:
    """The menu (``ask``, ``ask_password``, ``say``: input, read_secret, print)."""

    def __init__(
        self,
        users: Users,
        ask: Ask = input,
        ask_password: Ask = read_secret,
        say: Say = print,
    ):
        self.users = users
        self.ask = ask
        self.ask_password = ask_password
        self.say = say
        self.actions = (
            self._add_user,
            self._delete_user,
            self._change_password,
            self._new_api_key,
            self._test_password,
            self._change_level,
        )

    def run(self) -> int:
        """Show the menu until Exit; return the exit code."""
        try:
            while self._menu():
                pass
        except (EOFError, KeyboardInterrupt):
            self.say("")
        self.say("Exiting...")
        return 0

    def _menu(self) -> bool:
        self._show_help()
        choice = self.ask(f"Enter your choice [1-{EXIT}]: ").strip()
        if choice == EXIT:
            return False
        if not choice.isdigit() or not 1 <= int(choice) <= len(self.actions):
            self.say("Wrong selection. Try again...")
            return True
        index = int(choice) - 1
        self.say(f"----- {TITLES[index]} -----")
        self.actions[index]()
        return True

    def _show_help(self) -> None:
        title = 10 * "-" + " ePiframe user management " + 10 * "-"
        names = [f"{user.username} ({user.level.text})" for user in self.users.all()]
        self.say(title)
        self.say("-- Changes are used by the WebUI at once --")
        self.say("USERS:")
        self.say("\n".join(names) if names else "<NO USERS!>")
        self.say("")
        for number, entry in enumerate(MENU, start=1):
            self.say(f"{number}. {entry}")
        self.say(len(title) * "-")

    def _done(self, message: str) -> None:
        self.say(message)
        self.ask("Press Enter to continue...")

    def _existing_user(self) -> str:
        while True:
            username = self.ask("Username: ")
            if self.users.by_username(username):
                return username
            self.say("User doesn't exist!")

    def _new_username(self) -> str:
        while True:
            username = self.ask("Username: ")
            if not username:
                self.say("Username can't be empty!")
            elif self.users.by_username(username):
                self.say("User already exists!")
            else:
                return username

    def _password(self, username: str, prompt: str) -> str:
        while True:
            password = self.ask_password(prompt)
            try:
                self.users.authenticate(username, password)
            except UserError:
                self.say("Wrong password!")
            else:
                return password

    def _new_password(self, prompt: str) -> str:
        while True:
            password = self.ask_password(f"{prompt} [empty possible]: ")
            if password == self.ask_password(
                f"Confirm {prompt.lower()} [empty possible]: "
            ):
                return password
            self.say("Passwords are not the same!")

    def _level(self, default: Level) -> Level:
        self.say(LEVELS)
        while True:
            answer = self.ask(f"Level [viewer/control/admin, default {default.text}]: ")
            try:
                return Level.of(answer) if answer.strip() else default
            except ValueError as error:
                self.say(str(error))

    def _sure(self, question: str) -> bool:
        while True:
            answer = self.ask(f"{question} [y/N]: ").strip().lower() or "no"
            if answer in ANSWERS:
                return ANSWERS[answer]
            self.say("Please respond with 'yes' or 'no' (or 'y' or 'n')")

    def _add_user(self) -> None:
        username = self._new_username()
        password = self._new_password("Password")
        level = self._level(Level.ADMIN)
        self.users.add(username, password, level)
        log.info(USERS_ACTIONS_TAG + f"User {username} added ({level.text})!")
        self._done("USER ADDED SUCCESSFULLY!")

    def _change_level(self) -> None:
        username = self._existing_user()
        user = self.users.by_username(username)
        level = self._level(user.level if user else Level.ADMIN)
        self.users.set_level(username, level)
        log.info(USERS_ACTIONS_TAG + f"User {username} level changed to {level.text}!")
        self._done("LEVEL CHANGED SUCCESSFULLY!")

    def _delete_user(self) -> None:
        username = self._existing_user()
        if not self._sure("Do You really want to delete this user?"):
            self._done("USER WAS NOT DELETED")
            return
        self.users.delete(username)
        log.info(USERS_ACTIONS_TAG + f"User {username} deleted!")
        self._done("USER DELETED SUCCESSFULLY!")

    def _change_password(self) -> None:
        username = self._existing_user()
        current = self._password(username, "Current password: ")
        self.users.change_password(
            username, current, self._new_password("New password")
        )
        log.info(USERS_ACTIONS_TAG + f"User {username} password changed!")
        self._done("PASSWORD CHANGED SUCCESSFULLY!")

    def _new_api_key(self) -> None:
        username = self._existing_user()
        self._password(username, "Password: ")
        user = self.users.by_username(username)
        if (
            user
            and user.has_key
            and not self._sure("The current key stops working. Make a new one?")
        ):
            self._done("THE KEY WAS NOT CHANGED")
            return
        api_key = self.users.new_key(username)
        log.info(USERS_ACTIONS_TAG + f"User {username} got a new API key!")
        self.say("Copy the key now: it can't be shown again.")
        self._done(f"USER {username} API KEY: {api_key}")

    def _test_password(self) -> None:
        username = self._existing_user()
        self._password(username, "Password: ")
        self._done("YOU HAVE LOGGED IN SUCCESSFULLY!")
