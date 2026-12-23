"""``epiframe backup`` and ``epiframe restore``."""

from pathlib import Path

from epiframe.backup import BackupError
from epiframe.backup.archive import LARGEST, Backup, unpack
from epiframe.backup.crypto import PasswordNeeded
from epiframe.backup.extract import extract
from epiframe.backup.make import collect, file_name, save
from epiframe.backup.restore import Outcome, Plan, Target, check, restore, summary
from epiframe.config import paths
from epiframe.config.base import ConfigBase
from epiframe.config.paths import caller_path
from epiframe.core.console import Ask, Say, ask_yes, read_secret
from epiframe.plugins.installer import packages_command

PRIVATE_NOTE = (
    "Keep the file private: the settings hold your tokens and passwords"
    " (Telegram, weather, MQTT, plugins)."
)
LOGINS_NOTE = (
    "It also holds the logins (WebUI users, Google Drive key, logins of plugins)."
)
LOST_NOTE = "Without the password the backup can't be restored: don't lose it."
EXTRACTED_NOTE = (
    "The files aren't encrypted and hold the tokens and passwords of the settings{}:"
    " delete the folder when done (rm -r {})."
)


def outcome_lines(outcome: Outcome) -> list[str]:
    """What happened to the plugins that weren't here."""
    lines = [f"Plugin {name} installed" for name in outcome.installed]
    lines += [
        f"Plugin {name} not installed: {outcome.failed[name]}"
        for name in outcome.failed
    ]
    if outcome.packages:
        names = ", ".join(outcome.packages)
        lines.append(
            f"{names}: needs Python packages, run {packages_command()} on the frame"
            " before the restart"
        )
    return lines


def _notes(logins: bool, encrypted: bool) -> list[str]:
    """How to keep the file."""
    if encrypted:
        return [LOST_NOTE]
    return [PRIVATE_NOTE, LOGINS_NOTE] if logins else [PRIVATE_NOTE]


class BackupConsole:
    """The two commands (``ask``, ``ask_password``, ``say``: input, read_secret,
    print)."""

    def __init__(
        self,
        config: ConfigBase,
        ask: Ask = input,
        ask_password: Ask = read_secret,
        say: Say = print,
    ) -> None:
        self.target = Target(config, Path(paths.PLUGINS_DIR), Path(paths.USERS_DB_FILE))
        self.ask = ask
        self.ask_password = ask_password
        self.say = say

    # --------------------------------------------------------------- backup

    def _new_password(self) -> str:
        password = self.ask_password("Password of the backup: ")
        if not password:
            raise BackupError("The password can't be empty")
        if self.ask_password("The password again: ") != password:
            raise BackupError("The passwords differ")
        return password

    def backup(self, file: Path | None, logins: bool, encrypt: bool) -> int:
        password = self._new_password() if encrypt else ""
        target = self.target
        made = collect(target.config, target.plugins, target.users, logins)
        saved = save(made, file or caller_path(file_name(password)), password)
        self.say(f"Backup saved to {saved} (readable only by its owner)")
        for note in _notes(logins, bool(password)):
            self.say(note)
        return 0

    # -------------------------------------------------------------- restore

    def _read(self, file: Path) -> Backup:
        try:
            with file.open("rb") as opened:
                data = opened.read(LARGEST + 1)
        except OSError as error:
            raise BackupError(f"The backup can't be read: {error}") from error
        try:
            return unpack(data)
        except PasswordNeeded:
            return unpack(data, self.ask_password("Password of the backup: "))

    def restore(self, file: Path, only_check: bool, yes: bool) -> int:
        plan = check(self._read(file), self.target)
        self._show(plan)
        if only_check:
            return 0
        if not (yes or ask_yes(self.ask, "Restore it?", default=False)):
            self.say("Nothing was changed.")
            return 1
        outcome = restore(plan, self.target)
        for line in outcome_lines(outcome):
            self.say(line)
        self.say(f"Restored. What was there before is in {outcome.saved}.")
        self.say("Restart the service: sudo systemctl restart ePiframe")
        return 0

    def extract(self, file: Path, folder: Path) -> int:
        """Unpack the backup into ``folder``, nothing restored."""
        backup = self._read(file)
        names = extract(backup, folder)
        self.say(f"Backup of {backup.created}, ePiframe {backup.version}, in {folder}:")
        for name in names:
            self.say(f"  {name}")
        logins = " and the logins" if backup.logins else ""
        self.say(EXTRACTED_NOTE.format(logins, folder))
        return 0

    def _show(self, plan: Plan) -> None:
        backup = plan.backup
        self.say(f"Backup of {backup.created}, ePiframe {backup.version}:")
        for line in summary(plan):
            self.say(f"  - {line}")
        for note in plan.notes:
            self.say(f"  ! {note}")
