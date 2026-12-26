"""Locations of the configuration and data files.

The directories can be set with environment variables (the DEB package uses the
FHS layout: ``EPIFRAME_CONFIG_DIR=/etc/epiframe``,
``EPIFRAME_DATA_DIR=/var/lib/epiframe``,
``EPIFRAME_PLUGINS_DIR=/var/lib/epiframe/plugins``, see ``packaging/deb``).
Without them the 1.x layout is used: ``config.cfg`` in the ePiframe directory,
``misc/users.db`` and ``misc/secret.key`` (the WebUI session key),
``misc/display.lock`` (taken by whoever drives the display) and
``misc/display.json`` (refresh counter), see :mod:`epiframe.display.controller`,
``misc/schedule.json`` (the last photo change), see
:mod:`epiframe.service.timetable`,
``misc/service.running`` (there while the service runs) and ``misc/unclean.json``
(its last unclean stop), see :mod:`epiframe.service.unclean`, and
``misc/release.json`` (the newest release found), see
:mod:`epiframe.core.releases`, ``misc/before-restore.zip`` (the frame before the
last restored backup), see :mod:`epiframe.backup.restore`, ``misc/setup.pending``
(the first-run setup isn't done), see :mod:`epiframe.core.first_setup`, and
``misc/welcome.json``, see :mod:`epiframe.service.welcome`, and
``misc/notify.json``, see :mod:`epiframe.notify.memory`, and
``misc/update-failed.json``, see :mod:`epiframe.service.failed_update`,
``misc/update-started.json``, see :mod:`epiframe.core.updater`. The
service tells ``epiframe status`` the next photo change in
``/run/epiframe/status.json`` (in RAM: the systemd ``RuntimeDirectory`` of the
service, ``RUNTIME_DIRECTORY`` in its environment).
The display libraries (Waveshare ``waveshare_epd``, Pimoroni ``inky``) are looked
up in ``EPIFRAME_LIBRARY_DIR``, by default in ``lib`` of the ePiframe directory,
the plugins in ``EPIFRAME_PLUGINS_DIR`` (default ``plugins`` there). The values
are read once, on import, so the variables must be set before the process starts
(systemd ``Environment=``); child processes inherit them.

The ``epiframe`` command of install.sh and of the DEB package runs ePiframe in
the frame folder and sets ``EPIFRAME_CALLER_DIR`` to the folder it was started
in: :func:`caller_path` resolves the file names given on the command line (or
typed in a console dialog) against it.

The default configuration file is part of the package.
"""

import os
from pathlib import Path

CONFIG_DIR_ENV = "EPIFRAME_CONFIG_DIR"
DATA_DIR_ENV = "EPIFRAME_DATA_DIR"
LIBRARY_DIR_ENV = "EPIFRAME_LIBRARY_DIR"
PLUGINS_DIR_ENV = "EPIFRAME_PLUGINS_DIR"
CALLER_DIR_ENV = "EPIFRAME_CALLER_DIR"
RUNTIME_DIR_ENV = "RUNTIME_DIRECTORY"  # set by systemd for the service
DEFAULT_RUNTIME_DIR = "/run/epiframe"

LEGACY_CONFIG_DIR = ""
LEGACY_DATA_DIR = "misc"
# src/epiframe/config/paths.py -> the ePiframe directory (source checkout)
EPIFRAME_DIR = Path(__file__).resolve().parents[3]
LEGACY_LIBRARY_DIR = str(EPIFRAME_DIR / "lib")
LEGACY_PLUGINS_DIR = str(EPIFRAME_DIR / "plugins")


def _directory(variable: str, legacy: str) -> Path:
    # an empty variable counts as not set
    return Path(os.environ.get(variable) or legacy)


CONFIG_FILE = str(_directory(CONFIG_DIR_ENV, LEGACY_CONFIG_DIR) / "config.cfg")
CONFIG_FILE_DEFAULT = str(Path(__file__).with_name("config.default"))
USERS_DB_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "users.db")
SECRET_KEY_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "secret.key")
DISPLAY_LOCK_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "display.lock")
DISPLAY_STATE_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "display.json")
SCHEDULE_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "schedule.json")
TEMPORARY_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "temporary.json")
# the queue of the uploaded photos (the files and queue.json)
UPLOAD_DIR = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "uploads")
PLUGIN_PROBLEMS_FILE = str(
    _directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "plugin_problems.json"
)
# the plugin catalog of ePiframe_plugin, kept for the installer (offline)
PLUGIN_CATALOG_FILE = str(
    _directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "plugin_catalog.json"
)
SERVICE_MARKER_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "service.running")
UNCLEAN_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "unclean.json")
# what the frame had before the last restored backup (with the logins)
BEFORE_RESTORE_FILE = str(
    _directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "before-restore.zip"
)
# there until the first-run setup of the WebUI is done: its step (installers make it)
SETUP_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "setup.pending")
# what the welcome screen says, while it is on the display
WELCOME_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "welcome.json")
# left by install.sh when an update failed and went back
# the self-signed certificate of the HTTPS WebUI and its key (see core.certificate)
WEB_CERTIFICATE_FILE = str(
    _directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "web-certificate.pem"
)
WEB_KEY_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "web-certificate.key")
FAILED_UPDATE_FILE = str(
    _directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "update-failed.json"
)
# there while an update started by the frame runs (until the service tells it)
UPDATE_STARTED_FILE = str(
    _directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "update-started.json"
)
# what was notified about: the release, the daily summary
NOTIFY_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "notify.json")
RELEASE_FILE = str(_directory(DATA_DIR_ENV, LEGACY_DATA_DIR) / "release.json")
# in RAM, kept by systemd while the service runs (RuntimeDirectory=epiframe)
RUNTIME_DIR = Path(os.environ.get(RUNTIME_DIR_ENV) or DEFAULT_RUNTIME_DIR)
STATUS_FILE = str(RUNTIME_DIR / "status.json")
LIBRARY_DIR = str(_directory(LIBRARY_DIR_ENV, LEGACY_LIBRARY_DIR))
PLUGINS_DIR = str(_directory(PLUGINS_DIR_ENV, LEGACY_PLUGINS_DIR))


def caller_path(path: str | Path) -> Path:
    """A file given by the user: relative to the folder the command started in."""
    path = Path(path).expanduser()
    caller = os.environ.get(CALLER_DIR_ENV)
    return Path(caller) / path if caller and not path.is_absolute() else path
