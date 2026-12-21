"""Backup and restore of a frame: one archive with the settings, the list of the
plugins and their settings, their order and the tiles, and on request the logins
(WebUI users, Google Drive key, logins of the plugins), optionally encrypted with
a password. Used by the WebUI (*Backup* page) and ``epiframe backup`` /
``epiframe restore``."""


class BackupError(Exception):
    """The backup can't be made, read or restored (the message says why)."""
