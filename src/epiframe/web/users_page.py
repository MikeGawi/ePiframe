"""The *Users* page of the WebUI (``/users``): the users, their levels, passwords
and API keys.

An admin manages everybody; the others see only their own account, where they
change the password and the API key. The same is in the console (``epiframe users``).
Only the hash of a key is stored, so a new key is shown once, in the answer to the
request that made it.

An admin always stays: the last one can't be deleted or given a lower level while
there are other users (the console can do it).
"""

from collections.abc import Callable
from typing import Any

from flask import (
    Flask,
    abort,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_user

from epiframe.core.audit import audit
from epiframe.users.model import User
from epiframe.users.store import UserError
from epiframe.web.actor import who
from epiframe.web.api import allowed, check_level, login_required
from epiframe.web.context import context
from epiframe.web.csrf import check_csrf
from epiframe.web.extensions import Level
from epiframe.web.forms import ACTION

NO_ADMIN = "Not changed: the frame needs an admin, give another user this level first."


def _new_password() -> str:
    """The new password of the form, typed twice."""
    password = request.form.get("password", "")
    if not password or password != request.form.get("repeated", ""):
        raise UserError("Type the same new password twice.")
    return password


def add_first() -> bool:
    """Add the first user of the frame from the form, an admin, and log them in;
    whether it worked (the setup uses it too)."""
    try:
        user = _add(Level.ADMIN)
    except UserError as error:
        flash(f"Not added: {error}")
        return False
    login_user(user)
    flash("The WebUI asks for this login from now on.", "success")
    return True


def _add(level: Level) -> User:
    name = request.form.get("username", "").strip()
    user = context().users.add(name, _new_password(), level)
    audit(who(), f"user {name!r} added ({level.text})")
    return user


def _form_level() -> Level:
    try:
        return Level.of(request.form.get("level", ""))
    except ValueError as error:
        raise UserError(str(error)) from None


def _other_admin(user: User) -> bool:
    return any(
        other.level is Level.ADMIN and other.id != user.id
        for other in context().users.all()
    )


# ---------------------------------------------------------------------- actions
# each gets the user it is about and returns the new API key, if it made one


def _change_password(user: User) -> None:
    """Of the own account: with the current password."""
    current = request.form.get("current", "")
    context().users.change_password(user.username, current, _new_password())
    audit(who(), "own password changed")
    flash("Your password is changed.", "success")


def _set_password(user: User) -> None:
    context().users.set_password(user.username, _new_password())
    audit(who(), f"password of {user.username!r} set")
    flash(f"The password of {user.username} is changed.", "success")


def _set_level(user: User) -> None:
    level = _form_level()
    if level is not Level.ADMIN and not _other_admin(user):
        raise UserError(NO_ADMIN)
    context().users.set_level(user.username, level)
    audit(who(), f"level of {user.username!r} changed to {level.text}")
    flash(f"{user.username} is {level.text} now.", "success")


def _delete(user: User) -> None:
    users = context().users
    if len(users.all()) > 1 and not _other_admin(user):
        raise UserError(NO_ADMIN)
    audit(who(), f"user {user.username!r} deleted")
    users.delete(user.username)
    flash(f"{user.username} is deleted.", "success")


def _new_key(user: User) -> str:
    key = context().users.new_key(user.username)
    audit(who(), f"new API key of {user.username!r}")
    return key


def _revoke_key(user: User) -> None:
    context().users.revoke_key(user.username)
    audit(who(), f"API key of {user.username!r} revoked")
    flash(f"The API key of {user.username} doesn't work any more.", "success")


Action = Callable[[User], str | None]
KEY_ACTIONS: dict[str, Action] = {"key": _new_key, "revoke": _revoke_key}
OWN_ACTIONS = KEY_ACTIONS | {"password": _change_password}
ADMIN_ACTIONS = KEY_ACTIONS | {
    "reset": _set_password,
    "level": _set_level,
    "delete": _delete,
}


def _actions(user: User) -> dict[str, Action]:
    """What the user of the request may do with ``user``."""
    own = current_user.is_authenticated and current_user.id == user.id
    actions = OWN_ACTIONS if own else {}
    return actions | ADMIN_ACTIONS if allowed(Level.ADMIN) else actions


def _account() -> User | None:
    """The user of the request as stored now (``None``: no login)."""
    if not current_user.is_authenticated:
        return None
    return context().users.by_username(current_user.username)


def _act() -> Any:
    """Do what the form asks for."""
    user = context().users.by_username(request.form.get("username", ""))
    if user is None:  # deleted meanwhile, e.g. in another tab
        raise UserError("User doesn't exist!")
    action = _actions(user).get(request.form.get(ACTION, ""))
    if action is None:
        check_level(Level.ADMIN)  # 403 for the others
        abort(400)
    key = action(user)
    return _page(key, user.username) if key else redirect(url_for("users_page"))


def _add_user() -> Any:
    check_level(Level.ADMIN)
    if not context().users.login_needed():
        add_first()
    else:
        user = _add(_form_level())
        flash(f"{user.username} is added.", "success")
    return redirect(url_for("users_page"))


def _page(new_key: str = "", key_user: str = "") -> Any:
    users = context().users.all() if allowed(Level.ADMIN) else []
    response = make_response(
        render_template(
            "users.html",
            users=users,
            account=_account(),
            levels=list(Level),
            new_key=new_key,
            key_user=key_user,
        )
    )
    response.headers["Cache-Control"] = "no-store"  # a key is shown once
    return response


@login_required
def users_page() -> Any:
    if request.method == "GET":
        return _page()
    check_csrf()
    try:
        return _add_user() if request.form.get(ACTION) == "add" else _act()
    except UserError as error:
        flash(str(error))
        return redirect(url_for("users_page"))


def register(app: Flask) -> None:
    app.add_url_rule("/users", view_func=users_page, methods=("GET", "POST"))
