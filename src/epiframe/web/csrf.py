"""Protection against cross-site requests (CSRF).

Another site must not make the browser of a WebUI user change something on the
frame (next photo, reboot, settings...). The session cookie is
``SameSite=Lax``, but a link or a redirect from another site still sends it
(top-level navigation), and without users nothing needs the cookie at all. So:

- :func:`protect` (before every request) refuses a request that changes
  something (any method but GET/HEAD/OPTIONS, or an API endpoint declared with
  ``changes=True``, e.g. ``/api/action=``) when the browser says it comes from
  another site: ``Sec-Fetch-Site`` other than ``same-origin`` / ``none`` (typed
  in, a bookmark), or, from a browser without it, an ``Origin`` of another host.
  This covers ePiframe's pages, its REST API, the Google Drive setup and the
  websites of plugins. API clients (curl, Home Assistant...) send neither
  header; a request with a valid API key is never cross-site (another site
  doesn't know the key);
- a REST API request that changes something and is logged in by the WebUI
  session (not by an API key) needs the CSRF token of the session in the
  :data:`CSRF_HEADER` header: the WebUI's htmx requests send it
  (``hx-headers`` on the page's body), scripts of plugin pages can read it from
  the ``csrf-token`` meta tag (``layout.html`` pages: jQuery sends it; "Try" of the
  API docs: ``api-docs.js``);
- forms post the token in the :data:`CSRF_FIELD` field (``csrf_token()`` in a
  template) and their views call :func:`check_csrf` (plugins too, see the
  Plugin API documentation).
"""

from http import HTTPStatus
from typing import Any
from urllib.parse import urlsplit

from flask import abort, current_app, request, session
from flask_wtf.csrf import validate_csrf
from wtforms import ValidationError

from epiframe.web.api import API_PREFIX, declaration, error_response
from epiframe.web.auth import user_from_request

CSRF_FIELD = "csrf_token"
CSRF_HEADER = "X-CSRFToken"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Sec-Fetch-Site of the frame's own pages and of what the user typed in
OWN_SITE = frozenset({"same-origin", "none"})
CROSS_SITE = "Refused: a request from another site"
EXPIRED = "The form has expired, reload the page and try again."
SESSION_REFUSED = (
    "Refused: a change by the WebUI session needs its CSRF token"
    " (API clients: use the API key)"
)


def enabled() -> bool:
    """The token checks are on (tests turn them off with ``WTF_CSRF_ENABLED``)."""
    return bool(current_app.config.get("WTF_CSRF_ENABLED", True))


def token_valid() -> bool:
    """Whether the request carries the token of the session (a form field or
    the :data:`CSRF_HEADER` header)."""
    if not enabled():
        return True
    token = request.form.get(CSRF_FIELD) or request.headers.get(CSRF_HEADER)
    try:
        validate_csrf(token)
    except ValidationError:
        return False
    return True


def check_csrf() -> None:
    """``400`` for a posted form without the token of the session (a form sent
    by another site, or a page left open past the session)."""
    if not token_valid():
        abort(HTTPStatus.BAD_REQUEST, EXPIRED)


def changing() -> bool:
    """Whether the request changes something on the frame."""
    if request.endpoint == "static":
        return False
    if request.method not in SAFE_METHODS:
        return True
    endpoint = declaration(current_app.view_functions.get(request.endpoint or ""))
    return endpoint is not None and endpoint.changes


def cross_site() -> bool:
    """Whether the browser says the request comes from another site."""
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None:
        return site.lower() not in OWN_SITE
    origin = request.headers.get("Origin")
    return origin is not None and urlsplit(origin).netloc != request.host


def session_login() -> bool:
    """Whether the request is logged in by the WebUI session cookie."""
    return "_user_id" in session


def refused(message: str) -> Any:
    """``403``: JSON for the REST API, an error page otherwise."""
    if request.path.startswith(API_PREFIX):
        return error_response(message, HTTPStatus.FORBIDDEN)
    abort(HTTPStatus.FORBIDDEN, message)


def protect() -> Any:
    """Before every request: refuse a cross-site change and a REST API change
    by the WebUI session without the token (``None``: go on)."""
    message = refusal()
    return None if message is None else refused(message)


def refusal() -> str | None:
    """Why the request is refused, ``None`` if it isn't."""
    if not changing() or user_from_request(request) is not None:
        return None  # a valid API key: not sent by another site
    if cross_site():
        return CROSS_SITE
    return SESSION_REFUSED if session_change_without_token() else None


def session_change_without_token() -> bool:
    """A REST API change by the WebUI session without its token."""
    api_session = request.path.startswith(API_PREFIX) and session_login()
    return api_session and not token_valid()
