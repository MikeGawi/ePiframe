"""The *Backup* page of the WebUI (from Settings): makes a backup
(:mod:`epiframe.backup`) and restores one in two steps: the uploaded file is
checked and the page says what would change, then a button restores it.

The checked backup waits in the memory of the service (one, for
:data:`WAIT` seconds), never in a file: it can hold passwords and keys.
"""

import io
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from flask import (
    Flask,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
)

from epiframe.backup import BackupError
from epiframe.backup.archive import LARGEST, pack, unpack
from epiframe.backup.console import outcome_lines
from epiframe.backup.make import collect, file_name
from epiframe.backup.restore import Outcome, Plan, Target, check, restore, summary
from epiframe.config import paths
from epiframe.core.audit import audit
from epiframe.web.actor import who
from epiframe.web.api import level_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION

URL = "/backup"
EXTENSION = "epiframe-backup"
WAIT = 15 * 60  # seconds a checked backup can be restored in
NO_USERS = (
    "Not made: without a WebUI user anyone in the network could download the logins."
    " Add a user first (epiframe users), or run epiframe backup --logins on the frame."
)
EXPIRED = "The checked backup is gone (it waits 15 minutes): choose the file again."
RESTORED = "The backup is restored. Restart the service to load all of it."


@dataclass(frozen=True)
class _Checked:
    token: str
    plan: Plan
    until: float


class Waiting:
    """The checked backup until it is restored."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._checked: _Checked | None = None

    def put(self, plan: Plan) -> str:
        """Keep ``plan`` instead of the one before; returns its token."""
        token = secrets.token_urlsafe(16)
        self._checked = _Checked(token, plan, self._clock() + WAIT)
        return token

    def take(self, token: str) -> Plan | None:
        """The plan of ``token``, once; ``None``: another one or too late."""
        checked, self._checked = self._checked, None
        if checked is None or not secrets.compare_digest(
            checked.token.encode(), token.encode()
        ):
            return None
        return checked.plan if self._clock() <= checked.until else None


def _waiting() -> Waiting:
    return cast(Waiting, current_app.extensions[EXTENSION])


def _target() -> Target:
    frame = context().frame
    return Target(frame.saved_config(), frame.plugins.directory, context().users.path)


def _page(plan: Plan | None = None, token: str = "") -> str:
    return render_template(
        "backup.html",
        plan=plan,
        lines=summary(plan) if plan else [],
        token=token,
        login=context().users.login_needed(),
        unsaved=context().frame.config.unsaved,
        before=paths.BEFORE_RESTORE_FILE,
    )


def _refusal(logins: bool, password: str) -> str:
    """Why the backup isn't made (empty: it is)."""
    if logins and not context().users.login_needed():
        return NO_USERS
    if password != request.form.get("repeated", ""):
        return "Not made: the passwords differ."
    return ""


def _download(data: bytes, password: str) -> Any:
    response = send_file(
        io.BytesIO(data),
        mimetype="application/octet-stream",
        as_attachment=True,
        download_name=file_name(password),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _make() -> Any:
    logins, password = "logins" in request.form, request.form.get("password", "")
    refusal = _refusal(logins, password)
    if refusal:
        flash(refusal)
        return redirect(URL)
    target = _target()
    backup = collect(target.config, target.plugins, target.users, logins)
    data = pack(backup, password)
    audit(who(), f"backup made (logins: {logins}, encrypted: {bool(password)})")
    return _download(data, password)


def _check() -> Any:
    file = request.files.get("file")
    if file is None or not file.filename:
        flash("Choose the file of the backup first.")
        return redirect(URL)
    data = file.stream.read(LARGEST + 1)
    plan = check(unpack(data, request.form.get("password", "")), _target())
    return _page(plan, _waiting().put(plan))


def _report(outcome: Outcome) -> None:
    """The messages of the page, and the plugins that wait for a restart."""
    frame = context().frame
    for folder in (*outcome.changed, *outcome.installed):
        frame.plugins.mark_changed(folder)
    for line in outcome_lines(outcome):
        flash(line, "warning" if outcome.failed or outcome.packages else "success")
    flash(f"{RESTORED} What was there before is in {outcome.saved}.", "success")


def _restore() -> Any:
    plan = _waiting().take(request.form.get("token", ""))
    if plan is None:
        flash(EXPIRED)
        return redirect(URL)
    outcome = restore(plan, _target())
    context().frame.refresh()
    audit(who(), f"backup of {plan.backup.created} restored")
    _report(outcome)
    return redirect(URL)


ACTIONS: dict[str, Callable[[], Any]] = {
    "make": _make,
    "check": _check,
    "restore": _restore,
}


@level_required(Level.ADMIN)
def backup() -> Any:
    if request.method != "POST":
        return _page()
    check_csrf()
    action = ACTIONS.get(request.form.get(ACTION, ""))
    if action is None:
        abort(400)
    try:
        return action()
    except BackupError as error:
        flash(f"{error}.")
        return redirect(URL)


def register(app: Flask) -> None:
    app.extensions[EXTENSION] = Waiting()
    app.add_url_rule(URL, view_func=backup, methods=("GET", "POST"))
