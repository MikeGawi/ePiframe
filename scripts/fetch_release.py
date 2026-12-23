#!/usr/bin/env python3
"""Download an ePiframe DEB package of a GitHub release and check it.

``install.sh --update`` of a DEB installation runs it with the system Python
(stdlib only: the venv of ePiframe may not work, e.g. after a Python upgrade)::

    python3 scripts/fetch_release.py FOLDER ARCH                  # the newest release
    python3 scripts/fetch_release.py FOLDER ARCH --pre            # also pre-releases
    python3 scripts/fetch_release.py FOLDER ARCH --tag v2.5.0     # that release
    python3 scripts/fetch_release.py FOLDER ARCH --version 2.4.0  # the installed one

It downloads ``epiframe_<version>_<ARCH>.deb`` of the release into FOLDER (a
file of the same name that is there already is only checked) and checks it
against the ``SHA256SUMS`` of the release (CI makes both). A package that doesn't
match is deleted. It prints ``<version> <path>``; exit 1: an error (shown),
2: no such package, or its release has no ``SHA256SUMS`` (an older release).
"""

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

RELEASES_URL = "https://api.github.com/repos/MikeGawi/ePiframe/releases"
SUMS = "SHA256SUMS"
PACKAGE = "epiframe"
TIMEOUT = 60
ATTEMPTS = 3
PAUSE = 5  # seconds between the attempts
CHUNK = 1 << 16
NOT_FOUND = 2

Fetch = Callable[[str], bytes]


class Problem(Exception):
    """A download or check that failed."""


class Missing(Exception):
    """No package (with its sums) for the request."""


def fetch(url: str) -> bytes:
    """``url``, tried :data:`ATTEMPTS` times (GitHub sometimes fails for a while)."""
    request = urllib.request.Request(  # noqa: S310 (https only)
        url, headers={"Accept": "application/octet-stream, application/json"}
    )
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:  # noqa: S310
                data: bytes = answer.read()
                return data
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == ATTEMPTS:
                raise Problem(f"Can't download {url}: {error}") from error
            time.sleep(PAUSE)
    raise AssertionError  # pragma: no cover (the loop returns or raises)


def package_name(version: str, arch: str) -> str:
    return f"{PACKAGE}_{version}_{arch}.deb"


def deb_version(tag: str) -> str:
    """As build_deb.sh: v2.0.0-alpha.4 -> 2.0.0~a4, v2.5.0 -> 2.5.0."""
    short = {"alpha": "a", "beta": "b", "rc": "rc"}
    return re.sub(
        r"-(alpha|beta|rc)\.?",
        lambda found: "~" + short[found[1]],
        tag.removeprefix("v"),
    )


@dataclass(frozen=True)
class Asset:
    tag: str
    version: str
    url: str  # of the package
    sums: str  # of the SHA256SUMS of its release


def _asset(release: dict[str, Any], arch: str, version: str = "") -> Asset | None:
    """The package of ``release`` (of ``version`` when given), with its sums."""
    urls = {item["name"]: item["browser_download_url"] for item in release["assets"]}
    version = version or deb_version(release["tag_name"])
    name = package_name(version, arch)
    if name not in urls or SUMS not in urls:
        return None
    return Asset(release["tag_name"], version, urls[name], urls[SUMS])


def releases(get: Fetch) -> list[dict[str, Any]]:
    """The published releases, the newest first (drafts aren't listed)."""
    found: list[dict[str, Any]] = json.loads(get(f"{RELEASES_URL}?per_page=100"))
    return found


def choose(
    found: Sequence[dict[str, Any]],
    arch: str,
    *,
    tag: str = "",
    version: str = "",
    pre: bool = False,
) -> Asset:
    """The package asked for: of the newest release (``pre``: also a
    pre-release), of the release ``tag``, or the package ``version`` in any
    release; raise :class:`Missing`."""
    any_release = bool(version or pre)
    for release in _candidates(
        found, tag, any_release=any_release, every=bool(version)
    ):
        asset = _asset(release, arch, version)
        if asset is not None:
            return asset
    raise Missing(f"No checked package of {_wanted(tag, version)} for {arch}")


def _wanted(tag: str, version: str) -> str:
    return tag or version or "the newest release"


def _matches(release: dict[str, Any], tag: str, *, any_release: bool) -> bool:
    """Of ``tag``, else a release (``any_release``: also a pre-release)."""
    if tag:
        return bool(release["tag_name"] == tag)
    return any_release or not release["prerelease"]


def _candidates(
    found: Sequence[dict[str, Any]], tag: str, *, any_release: bool, every: bool
) -> Sequence[dict[str, Any]]:
    """The releases to look in: only the newest one, unless ``every``."""
    matching = [item for item in found if _matches(item, tag, any_release=any_release)]
    return matching if every else matching[:1]


def expected_sum(sums: bytes, name: str) -> str:
    """The SHA-256 of ``name`` in a ``sha256sum`` file."""
    for line in sums.decode().splitlines():
        digest, _, file = line.partition(" ")
        if file.strip().lstrip("*") == name:
            return digest.lower()
    raise Problem(f"{name} is not in {SUMS}")


def file_sum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def download(asset: Asset, folder: Path, arch: str, get: Fetch) -> Path:
    """The checked package in ``folder``."""
    path = folder / package_name(asset.version, arch)
    expected = expected_sum(get(asset.sums), path.name)
    if not path.is_file() or file_sum(path) != expected:
        part = path.with_name(path.name + ".part")
        part.write_bytes(get(asset.url))
        part.replace(path)
    if file_sum(path) != expected:
        path.unlink()
        raise Problem(f"{path.name} doesn't match {SUMS} of {asset.tag}: not used")
    return path


def parse(arguments: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("arch")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--tag", default="")
    which.add_argument("--version", default="")
    which.add_argument("--pre", action="store_true")
    return parser.parse_args(arguments)


def fetch_package(options: argparse.Namespace, get: Fetch) -> tuple[Asset, Path]:
    asset = choose(
        releases(get),
        options.arch,
        tag=options.tag,
        version=options.version,
        pre=options.pre,
    )
    return asset, download(asset, options.folder, options.arch, get)


def main(arguments: Sequence[str] | None = None, get: Fetch | None = None) -> int:
    options = parse(sys.argv[1:] if arguments is None else arguments)
    try:
        asset, path = fetch_package(options, get or fetch)
    except Missing as missing:
        print(missing, file=sys.stderr)
        return NOT_FOUND
    except (Problem, OSError, ValueError, KeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(asset.version, path)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
