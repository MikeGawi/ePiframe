"""Who sends a WebUI or REST API request, for the audit lines
(:mod:`epiframe.core.audit`)."""

import flask_login
from flask import current_app, request, session


def address() -> str:
    return request.remote_addr or "unknown address"


def who() -> str:
    """``WebUI user 'alice' (192.168.1.20)``, ``API key of 'alice' (...)`` or
    ``Without login (...)`` (a frame without users)."""
    user = flask_login.current_user
    if current_app.config.get("LOGIN_DISABLED") or not user.is_authenticated:
        return f"Without login ({address()})"
    # Flask-Login keeps a logged-in WebUI user in the session; the user of an
    # API key (the request loader) is loaded for each request instead
    how = "WebUI user" if session.get("_user_id") else "API key of"
    return f"{how} {user.username!r} ({address()})"


def current_name() -> str:
    """The name of the user of the request (empty without login), e.g. for the
    caption of an uploaded photo."""
    user = flask_login.current_user
    if current_app.config.get("LOGIN_DISABLED") or not user.is_authenticated:
        return ""
    return str(user.username)
