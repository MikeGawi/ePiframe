"""Google APIs for plugins with the service account key of ePiframe.

The key of Google Drive (``drive_key_file``, a JSON key of a service account) is
shared: a plugin reading e.g. a calendar uses it when its own setting is empty
(:func:`key_file`), so one Cloud project and one key serve all. The service
account reads what is shared with its e-mail (:attr:`ServiceAccount.email`).

:func:`service_account` gives a session of the network helper (time limits,
retries: :mod:`epiframe.plugins.network`) authorized with the key, or a
:class:`GoogleKeyError` that says what is wrong: often an OAuth client file
(``credentials.json`` of a Desktop app) instead of a service account key.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account as google_service_account

from epiframe.plugins.base import Settings
from epiframe.plugins.network import RETRIES, TIMEOUT, prepare

DRIVE_KEY = "drive_key_file"  # the entry of ePiframe's config.cfg
OAUTH_CLIENT = (
    "it is an OAuth client (credentials.json of a Desktop or Web app), not a"
    " service account key: create a key of a service account (IAM & Admin ->"
    " Service accounts -> Keys -> Add key -> JSON), e.g. the drive_key_file of"
    " ePiframe"
)


class GoogleKeyError(Exception):
    """The key can't be used (says why)."""


@dataclass(frozen=True)
class ServiceAccount:
    session: AuthorizedSession
    email: str  # share what the plugin reads with it


def key_file(own: str, global_config: Settings) -> str:
    """The plugin's own key file, else the key of Google Drive."""
    return own or global_config.get(DRIVE_KEY)


def oauth_client(path: str) -> bool:
    """Whether ``path`` is the JSON of an OAuth client (not usable here)."""
    try:
        content = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(content, dict) and bool({"installed", "web"} & content.keys())


def service_account(
    path: str,
    scopes: Sequence[str],
    *,
    timeout: float = TIMEOUT,
    retries: int = RETRIES,
) -> ServiceAccount:
    """The account of the key file ``path`` with ``scopes``; raises
    :class:`GoogleKeyError`."""
    try:
        credentials = google_service_account.Credentials.from_service_account_file(  # type: ignore[no-untyped-call]
            path, scopes=list(scopes)
        )
    except (OSError, ValueError, AttributeError) as error:  # [] or null too
        reason = OAUTH_CLIENT if oauth_client(path) else error
        raise GoogleKeyError(f"Can't read the key file {path}: {reason}") from error
    session = AuthorizedSession(credentials)  # type: ignore[no-untyped-call]
    prepare(session, timeout=timeout, retries=retries)
    return ServiceAccount(session, str(credentials.service_account_email))
