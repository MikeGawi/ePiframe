"""New ePiframe releases on GitHub.

The service asks the GitHub API for the releases once a day
(``check_new_version``) and keeps the newest one that is newer than the running
version in ``release.json`` of the data folder; the WebUI status bar and
``epiframe status`` show it from there, ``epiframe doctor`` asks GitHub itself.
Releases are followed like ``install.sh --update`` does: pre-releases (e.g.
``v2.1.0-alpha.1``) only by a frame that runs a pre-release.
"""

import json
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import requests

from epiframe.config import paths
from epiframe.core.files import write_text_atomic
from epiframe.core.logs import get_logger
from epiframe.version import VERSION

API_URL = "https://api.github.com/repos/MikeGawi/ePiframe/releases"
API_HEADERS = {"Accept": "application/vnd.github+json"}
PAGE_SIZE = 30  # the newest releases asked for
MAX_NOTES = 20_000  # characters of the release notes kept
TIMEOUT = 15  # seconds
CHECK_EVERY = 24 * 3600  # seconds between the checks
RETRY_AFTER = 3600  # seconds after a failed check
DEB_CONFIG_DIR = "/etc/epiframe"  # the configuration folder of the DEB package
# the update steps: INSTALL.md on the docs site (it shows master, the newest
# release, which is the one offered); anchors of the headings as the site makes them
INSTALL_URL = "https://mikegawi.github.io/ePiframe/install/#{anchor}"
UPDATE_ANCHOR = "update"  # ## Update
DEB_INSTALLER = "/opt/epiframe/install.sh"  # of the DEB package
DEB_ANCHOR = "update-the-deb-package"  # ### Update the DEB package

# v2.0.0, v2.1.0-alpha.1 (tags) and 2.1.0a1 (Python package versions)
VERSION_PATTERN = re.compile(
    r"^v?(?P<release>\d+(?:\.\d+)*)"
    r"(?:-?(?P<pre>alpha|beta|rc|a|b)\.?(?P<number>\d+))?$"
)
PRE_RELEASES = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "rc": 2}
FINAL = 3  # a release sorts after its pre-releases

VersionKey = tuple[tuple[int, ...], int, int]

log = get_logger("releases")


def version_key(text: str) -> VersionKey | None:
    """A key to compare versions with, ``None`` if ``text`` is not a version."""
    match = VERSION_PATTERN.match(text.strip())
    if not match:
        return None
    release = tuple(int(part) for part in match["release"].split("."))
    if not match["pre"]:
        return release, FINAL, 0
    return release, PRE_RELEASES[match["pre"]], int(match["number"])


def is_pre_release(key: VersionKey) -> bool:
    return key[1] < FINAL


@dataclass(frozen=True)
class Release:
    tag: str  # e.g. v2.1.0
    url: str  # its page on GitHub (the release notes and the DEB packages)
    # the release notes (Markdown of GitHub), shown before an update
    notes: str = field(default="", compare=False, repr=False)


def parse_releases(data: Iterable[dict[str, Any]]) -> list[Release]:
    """The published releases of an answer of the GitHub API."""
    return [
        Release(
            str(item["tag_name"]),
            str(item.get("html_url", "")),
            str(item.get("body") or "")[:MAX_NOTES],
        )
        for item in data
        if not item.get("draft") and version_key(str(item.get("tag_name", "")))
    ]


def fetch(timeout: float = TIMEOUT) -> list[Release]:
    """The newest releases on GitHub; raises ``requests.RequestException`` or
    ``ValueError`` (an answer that is not a list of releases)."""
    response = requests.get(
        API_URL,
        params={"per_page": str(PAGE_SIZE)},
        headers=API_HEADERS,
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, list):
        raise ValueError("Not a list of releases!")
    return parse_releases(data)


def newest(releases: Iterable[Release], current: str = VERSION) -> Release | None:
    """The newest release after ``current`` (pre-releases only after a
    pre-release), ``None`` when ``current`` is the newest (or not a version)."""
    current_key = version_key(current)
    found = [
        (key, release)
        for release in releases
        if (key := version_key(release.tag)) and _follows(key, current_key)
    ]
    return max(found, key=lambda item: item[0], default=(None, None))[1]


def _follows(key: VersionKey, current: VersionKey | None) -> bool:
    """Whether ``key`` is a version to update to from ``current``."""
    if current is None:
        return False
    return key > current and (is_pre_release(current) or not is_pre_release(key))


def deb_installed() -> bool:
    """Whether ePiframe runs from the DEB package (else: install.sh)."""
    return Path(paths.CONFIG_FILE).parent == Path(DEB_CONFIG_DIR)


def install_url(deb: bool) -> str:
    """The update steps in INSTALL.md on the docs site (install.sh or the DEB
    package)."""
    return INSTALL_URL.format(anchor=DEB_ANCHOR if deb else UPDATE_ANCHOR)


def update_hint(release: Release) -> str:
    """How to update to ``release`` (install.sh or the DEB package)."""
    deb = deb_installed()
    steps = install_url(deb)
    if deb:
        return (
            f"Update: sudo {DEB_INSTALLER} --update (see {steps})."
            f" What is new: {release.url}"
        )
    return (
        f"Update: sudo ./install.sh --update in the ePiframe folder (see {steps})."
        f" What is new: {release.url}"
    )


# ------------------------------------------------------------ the stored state


@dataclass(frozen=True)
class State:
    """The last successful check: for which version, when, what it found."""

    version: str
    checked: float
    newest: Release | None


def read_state(path: str | None = None) -> State | None:
    try:
        data = json.loads(Path(path or paths.RELEASE_FILE).read_text())
        found = data["newest"]
        release = (
            Release(found["tag"], found["url"], str(found.get("notes", "")))
            if found
            else None
        )
        return State(str(data["version"]), float(data["checked"]), release)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def new_release(path: str | None = None) -> Release | None:
    """The newer release found by the last check of this version."""
    state = read_state(path)
    return state.newest if state and state.version == VERSION else None


class ReleaseCheck:
    """The daily check of the service; :meth:`run` asks GitHub when it is due."""

    def __init__(
        self,
        fetcher: Callable[[], list[Release]] = fetch,
        path: str | None = None,
    ) -> None:
        self.fetcher = fetcher
        self.path = path
        self.failed: float | None = None  # time of the last failed check

    def due(self, now: float) -> bool:
        if self.failed is not None and now - self.failed < RETRY_AFTER:
            return False
        state = read_state(self.path)
        return (
            state is None
            or state.version != VERSION
            or (not 0 <= now - state.checked < CHECK_EVERY)
        )

    def run(self, now: float | None = None) -> None:
        moment = time.time() if now is None else now
        if not self.due(moment):
            return
        try:
            found = newest(self.fetcher())
        except (requests.RequestException, ValueError) as error:
            if self.failed is None:  # once until a check works again
                log.warning(f"Can't check for a new ePiframe version: {error}")
            self.failed = moment
            return
        self.failed = None
        self._save(State(VERSION, moment, found))

    def _save(self, state: State) -> None:
        previous = read_state(self.path)
        if state.newest and (previous is None or previous.newest != state.newest):
            log.info(f"ePiframe {state.newest.tag} is available: {state.newest.url}")
        write_text_atomic(
            self.path or paths.RELEASE_FILE, json.dumps(asdict(state)) + "\n"
        )
