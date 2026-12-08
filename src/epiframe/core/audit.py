"""Who did what: one log line for each change made through the WebUI, the REST
API or the Telegram bot (a command, an uploaded photo, saved settings, a login).

``who`` says who it was, e.g. ``WebUI user 'alice' (192.168.1.20)``,
``API key of 'kitchen' (192.168.1.30)`` or ``Telegram chat 12345 (Bob)``. What
only shows something (the status, the photo) is not logged: a dashboard asking
every few seconds would fill the log.
"""

import logging

from epiframe.core.logs import get_logger

log = get_logger("audit")


def audit(who: str, what: str, *, warning: bool = False) -> None:
    """Log that ``who`` did ``what`` (``warning``: e.g. a failed login)."""
    log.log(logging.WARNING if warning else logging.INFO, "%s: %s", who, what)
