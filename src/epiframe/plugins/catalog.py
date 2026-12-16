"""The plugin catalog: ``catalog/plugins.json`` of the plugin template
(``ePiframe_plugin``), the list of the WebUI installer.

It is fetched from GitHub with its ETag and kept in the data folder
(:data:`epiframe.config.paths.PLUGIN_CATALOG_FILE`), so the list stays when the
frame is offline. Only entries of GitHub repositories can be installed (the
installer downloads their ZIP archive); a wrong entry is skipped, not the list.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import requests

from epiframe.config import paths
from epiframe.plugins.manager import needs_newer
from epiframe.plugins.network import (
    DataCache,
    NetworkError,
    Request,
    fetch_json,
    new_session,
)
from epiframe.version import __version__

CATALOG_URL = (
    "https://raw.githubusercontent.com/MikeGawi/ePiframe_plugin/master"
    "/catalog/plugins.json"
)
CATALOG_SITE = "https://mikegawi.github.io/ePiframe_plugin/"
OFFICIAL = "mikegawi"  # the owner of the official plugins (GitHub, any case)
GITHUB = re.compile(
    r"^https://github\.com/(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)"
    r"/(?P<repo>[A-Za-z0-9._-]+?)(?:\.git)?/?$"
)


@dataclass(frozen=True)
class Service:
    """An external service the plugin uses: ``key``: it needs an API key or an
    account, ``paid``: it costs money."""

    name: str
    url: str
    key: bool
    paid: bool


@dataclass(frozen=True)
class Entry:
    """A plugin of the catalog; ``name`` is its folder on the frame."""

    name: str
    url: str
    owner: str
    repo: str
    author: str
    description: str
    types: tuple[str, ...]
    services: tuple[Service, ...]
    epiframe: str  # the minimal ePiframe version, e.g. 2.4

    @property
    def official(self) -> bool:
        return self.owner.lower() == OFFICIAL

    def unsupported(self, version: str = __version__) -> str:
        """Why it can't run on ePiframe ``version``; empty: it can."""
        return needs_newer(self.epiframe, version)


def _service(item: Any) -> Service:
    return Service(
        str(item["name"]), str(item["url"]), bool(item["key"]), bool(item["paid"])
    )


def parse_entry(item: Any) -> Entry | None:
    """The entry of a JSON item, ``None``: it is wrong or not on GitHub."""
    try:
        name, url = str(item["name"]), str(item["url"])
        found = GITHUB.match(url)
        if not (name.isidentifier() and found):
            return None
        return _entry(item, name, url, found)
    except (KeyError, TypeError, ValueError):
        return None


def _entry(item: Any, name: str, url: str, found: re.Match[str]) -> Entry:
    return Entry(
        name=name,
        url=url,
        owner=found["owner"],
        repo=found["repo"],
        author=str(item.get("author", found["owner"])),
        description=str(item.get("description", "")),
        types=tuple(str(kind) for kind in item.get("types", [])),
        services=tuple(_service(service) for service in item.get("services", [])),
        epiframe=str(item.get("epiframe", "")),
    )


def parse_catalog(data: Any) -> list[Entry]:
    """The good entries of ``plugins.json`` (one entry per folder name: the
    first), sorted by name."""
    items = data.get("plugins", []) if isinstance(data, dict) else []
    entries: dict[str, Entry] = {}
    for item in items if isinstance(items, list) else []:
        entry = parse_entry(item)
        if entry is not None:
            entries.setdefault(entry.name, entry)
    return sorted(entries.values(), key=lambda entry: entry.name.lower())


@dataclass(frozen=True)
class Catalog:
    """The entries, when they were fetched and why they are the kept ones
    (``error``: no connection or an error of GitHub)."""

    entries: list[Entry]
    fetched: datetime | None = None
    error: str = ""

    def find(self, name: str) -> Entry | None:
        return next((entry for entry in self.entries if entry.name == name), None)


def read_catalog(session: requests.Session | None = None) -> Catalog:
    """The catalog from GitHub, the kept one when it can't be fetched (empty with
    the error when there is none)."""
    cache = DataCache(paths.PLUGIN_CATALOG_FILE)
    try:
        fetched = fetch_json(session or new_session(), Request(CATALOG_URL), cache)
    except NetworkError as error:
        return Catalog([], None, str(error))
    kept = str(fetched.error) if fetched.error else ""
    return Catalog(parse_catalog(fetched.data), fetched.fetched, kept)
