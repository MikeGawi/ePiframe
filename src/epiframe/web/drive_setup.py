"""The Google Drive setup page (``/drive``): steps, key upload, access check.

One Blueprint for two apps: the WebUI (behind its login) and the temporary
server of ``epiframe setup-drive --web`` (behind a one-time link, see
:mod:`epiframe.web.drive_setup_server`). Both use the
:mod:`epiframe.sources.drive_setup` backend, as the console setup does.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, cast

from flask import Blueprint, Flask, abort, current_app, render_template, request

from epiframe.config.base import ConfigBase
from epiframe.core.logs import get_logger
from epiframe.sources.drive import Drive, DriveClient, folder_ids
from epiframe.sources.drive_setup import (
    SHARE_STEP,
    STEPS,
    FolderCheck,
    KeyFileError,
    ServiceAccountKey,
    SetupReport,
    check,
    explain,
    read_key,
    save_config,
    save_key,
)
from epiframe.web.fragments import htmx_request

log = get_logger("web")

EXTENSION = "epiframe_drive_setup"
MAX_KEY_SIZE = 64 * 1024  # a key file has about 2.4 KB
NO_KEY = "Upload the service account key first (step 2)."

Guard = Callable[[], Any]  # None to go on, or the answer instead of the view


def _nothing() -> None:
    return None


@dataclass
class DriveSetup:
    """What the page works with (kept in ``app.extensions``)."""

    config: Callable[[], ConfigBase]  # the current configuration
    layout: str = "base.html"  # the page frame the page extends
    connect: Callable[[str], Drive] = DriveClient.from_key_file
    report: Callable[[str], None] = log.info  # progress messages
    saved: Callable[[], None] = _nothing  # after the settings are saved
    done_text: str = "The Google Drive source is enabled."

    def install(self, app: Flask) -> None:
        app.extensions[EXTENSION] = self

    @property
    def key_file(self) -> str:
        return self.config().get("drive_key_file")


def setup() -> DriveSetup:
    return cast(DriveSetup, current_app.extensions[EXTENSION])


@dataclass(frozen=True)
class KeyState:
    """The stored key: ``key`` if it can be used, otherwise ``problem``."""

    file: str
    key: ServiceAccountKey | None = None
    problem: str = ""
    message: str = field(default="")  # what the last upload did


def key_state(message: str = "") -> KeyState:
    file = setup().key_file
    try:
        return KeyState(file, read_key(file), message=message)
    except FileNotFoundError:
        return KeyState(file, problem="No key yet.", message=message)
    except (OSError, KeyFileError) as error:
        return KeyState(file, problem=str(error), message=message)


def _render_key(state: KeyState, error: str = "") -> str:
    return render_template(
        "drive/_key.html", state=state, error=error, share=SHARE_STEP
    )


# ------------------------------------------------------------------------ views


def page() -> Any:
    config = setup().config()
    return render_template(
        "drive/page.html",
        layout=setup().layout,
        steps=STEPS,
        share=SHARE_STEP,
        state=key_state(),
        folders=config.get("drive_folders"),
        enabled=bool(config.getint("use_drive")),
    )


def _uploaded_key() -> str:
    file = request.files.get("key")
    if file is None or not file.filename:
        raise KeyFileError("No key file!")
    content = file.stream.read(MAX_KEY_SIZE + 1)
    if len(content) > MAX_KEY_SIZE:
        raise KeyFileError("This file is too big for a service account key!")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise KeyFileError("The key file is not a text file!") from None


def upload_key() -> Any:
    target = setup().key_file
    try:
        key = save_key(_uploaded_key(), target)
    except (OSError, KeyFileError) as error:
        return _render_key(key_state(), str(error))
    setup().report(f"Key of {key.account} saved to {target}")
    return _render_key(key_state(f"Key of {key.account} saved."))


def _folders() -> list[str]:
    return folder_ids(request.form.get("folders", ""))


def _check(folders: list[str]) -> SetupReport:
    state = key_state()
    if state.key is None:
        return SetupReport("", problem=f"{state.problem} {NO_KEY}")
    try:
        drive = setup().connect(state.file)
    except Exception as error:  # e.g. a broken private key
        return SetupReport(state.key.account, problem=explain(error, state.key))
    return check(drive, folders, state.key)


def _folder_line(item: FolderCheck) -> str:
    name = f"{item.name} ({item.folder})" if item.name else item.folder
    if item.problem:
        return f"  [!!] {name}: {item.problem}"
    return (
        f"  [OK] {name}: {item.photos} photos and {item.subfolders} subfolders"
        " directly in it"
    )


def report_lines(report: SetupReport) -> list[str]:
    """The check result as text (the console of the temporary server)."""
    lines = [_folder_line(item) for item in report.folders]
    if report.problem:
        lines.append(f"  [!!] {report.problem}")
    return lines


def check_access() -> Any:
    try:
        folders = _folders()
    except ValueError as error:
        return render_template("drive/_result.html", error=str(error))
    report = _check(folders)
    setup().report("Access check:\n" + "\n".join(report_lines(report)))
    return render_template("drive/_result.html", report=report)


def save() -> Any:
    try:
        folders = _folders()
    except ValueError as error:
        return render_template("drive/_result.html", error=str(error))
    current = setup()
    config = current.config()
    save_config(config, current.key_file, folders)
    current.report(f"Saved to {config.path}: Google Drive source enabled.")
    current.saved()
    return render_template("drive/_result.html", saved=current.done_text)


# -------------------------------------------------------------------- blueprint


def _post_from_htmx() -> None:
    """Changes come from htmx only: a cross-site form can't send its header."""
    if request.method == "POST" and not htmx_request():
        abort(HTTPStatus.BAD_REQUEST)


def create_blueprint(guard: Guard = _nothing) -> Blueprint:
    """The page at ``/drive``; ``guard`` runs before each view (login, token)."""
    blueprint = Blueprint("drive_setup", __name__, url_prefix="/drive")
    blueprint.before_request(guard)
    blueprint.before_request(_post_from_htmx)
    blueprint.add_url_rule("", "page", page)
    blueprint.add_url_rule("/key", "upload_key", upload_key, methods=["POST"])
    blueprint.add_url_rule("/check", "check", check_access, methods=["POST"])
    blueprint.add_url_rule("/save", "save", save, methods=["POST"])
    return blueprint
