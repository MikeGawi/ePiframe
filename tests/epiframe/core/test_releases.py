import json
import logging
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

import pytest
import requests
import requests_mock

from epiframe.config import paths
from epiframe.core.releases import (
    API_URL,
    CHECK_EVERY,
    DEB_ANCHOR,
    RETRY_AFTER,
    UPDATE_ANCHOR,
    Release,
    ReleaseCheck,
    State,
    fetch,
    install_url,
    is_pre_release,
    new_release,
    newest,
    parse_releases,
    read_state,
    update_hint,
    version_key,
)
from epiframe.version import VERSION

INSTALL_MD = Path(__file__).resolve().parents[3] / "INSTALL.md"


def release(tag: str) -> Release:
    return Release(tag, f"https://github.com/MikeGawi/ePiframe/releases/tag/{tag}")


RELEASES = [
    release(tag)
    for tag in ("v2.1.0-alpha.1", "v2.0.1", "v2.0.0", "v2.0.0-alpha.4", "v1.9.6")
]


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("v2.0.1", ((2, 0, 1), 3, 0)),
        ("2.0.1", ((2, 0, 1), 3, 0)),
        ("v2.0.0-alpha.4", ((2, 0, 0), 0, 4)),
        ("2.1.0a1", ((2, 1, 0), 0, 1)),
        ("v2.1.0-beta.2", ((2, 1, 0), 1, 2)),
        ("v2.1.0-rc.1", ((2, 1, 0), 2, 1)),
        (" v10.0 ", ((10, 0), 3, 0)),
        ("latest", None),
        ("v2.0.0-dev", None),
        ("", None),
    ],
)
def test_version_key(text: str, key: object) -> None:
    assert version_key(text) == key


def test_versions_in_order() -> None:
    tags = ["v2.0.0", "v1.9.6", "v2.0.0-rc.1", "v2.0.0-alpha.4", "v2.0.0-beta.1"]

    assert sorted(tags, key=version_key) == [  # type: ignore[arg-type]
        "v1.9.6",
        "v2.0.0-alpha.4",
        "v2.0.0-beta.1",
        "v2.0.0-rc.1",
        "v2.0.0",
    ]


def test_is_pre_release() -> None:
    assert is_pre_release(version_key("v2.1.0-alpha.1"))  # type: ignore[arg-type]
    assert not is_pre_release(version_key("v2.1.0"))  # type: ignore[arg-type]


def test_parse_releases() -> None:
    data: list[dict[str, Any]] = [
        {"tag_name": "v2.0.1", "html_url": "https://example.com/v2.0.1"},
        {"tag_name": "v2.1.0", "html_url": "https://example.com/v2.1.0", "draft": True},
        {"tag_name": "nightly", "html_url": "https://example.com/nightly"},
        {"tag_name": "v1.0.0"},
        {"html_url": "https://example.com/none"},
    ]

    assert parse_releases(data) == [
        Release("v2.0.1", "https://example.com/v2.0.1"),
        Release("v1.0.0", ""),
    ]


def test_fetch() -> None:
    with requests_mock.Mocker() as http:
        http.get(API_URL, json=[{"tag_name": "v2.0.1", "html_url": "https://x"}])

        assert fetch() == [Release("v2.0.1", "https://x")]
        assert http.last_request.qs == {"per_page": ["30"]}
        assert http.last_request.headers["Accept"] == "application/vnd.github+json"


def test_fetch_not_a_list() -> None:
    with requests_mock.Mocker() as http:
        http.get(API_URL, json={"message": "API rate limit exceeded"})

        with pytest.raises(ValueError, match="Not a list"):
            fetch()


def test_fetch_error() -> None:
    with requests_mock.Mocker() as http:
        http.get(API_URL, status_code=403)

        with pytest.raises(requests.HTTPError):
            fetch()


@pytest.mark.parametrize(
    ("current", "expected"),
    [
        ("v2.0.1", None),
        ("v2.0.0", "v2.0.1"),
        ("v1.9.6", "v2.0.1"),
        ("v2.0.0-alpha.4", "v2.1.0-alpha.1"),  # a pre-release follows them
        ("v2.1.0-alpha.1", None),
        ("v3.0.0", None),
        ("unknown", None),
    ],
)
def test_newest(current: str, expected: str | None) -> None:
    found = newest(RELEASES, current)

    assert (found.tag if found else None) == expected


def test_newest_of_the_running_version() -> None:
    assert newest([release("v999.0.0")]) == release("v999.0.0")
    assert newest([]) is None


def test_update_hint_install_sh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paths, "CONFIG_FILE", "/home/pi/ePiframe/config.cfg")

    hint = update_hint(release("v2.1.0"))

    assert hint.startswith("Update: sudo ./install.sh --update in the ePiframe folder")
    assert "(see https://mikegawi.github.io/ePiframe/install/#update)" in hint
    assert hint.endswith("/releases/tag/v2.1.0")


def test_update_hint_deb(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paths, "CONFIG_FILE", "/etc/epiframe/config.cfg")

    hint = update_hint(release("v2.1.0"))

    assert hint.startswith("Download the DEB package of v2.1.0 for this device from")
    assert "sudo apt install ./epiframe_<version>_<architecture>.deb" in hint
    assert hint.endswith(
        "(see https://mikegawi.github.io/ePiframe/install/#install-the-deb-package)"
    )


@pytest.mark.parametrize(
    ("deb", "anchor"), [(False, "update"), (True, "install-the-deb-package")]
)
def test_install_url(deb: bool, anchor: str) -> None:
    assert install_url(deb) == f"https://mikegawi.github.io/ePiframe/install/#{anchor}"


def site_anchor(heading: str) -> str:
    """The anchor the docs site gives a Markdown heading: the default slugify of
    Python-Markdown's toc extension, which Zensical uses."""
    text = unicodedata.normalize("NFKD", heading).encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    return re.sub(r"[-\s]+", "-", text)


def test_install_anchors_exist() -> None:
    """The update links point at headings that INSTALL.md has (renaming one of
    them breaks the links of the releases already installed)."""
    headings = re.findall(r"^#+ (.+)$", INSTALL_MD.read_text(encoding="utf-8"), re.M)
    anchors = {site_anchor(heading) for heading in headings}

    assert {UPDATE_ANCHOR, DEB_ANCHOR} <= anchors


# ------------------------------------------------------------------- the state


def write_state(version: str = VERSION, checked: float = 1000, tag: str = "") -> None:
    found = {"tag": tag, "url": release(tag).url} if tag else None
    Path(paths.RELEASE_FILE).write_text(
        json.dumps({"version": version, "checked": checked, "newest": found})
    )


def test_read_state() -> None:
    write_state(tag="v9.0.0")

    assert read_state() == State(VERSION, 1000, release("v9.0.0"))


def test_read_state_nothing_newer() -> None:
    write_state()

    assert read_state() == State(VERSION, 1000, None)


@pytest.mark.parametrize("content", [None, "not json", "{}", '{"newest": 1}', "[]"])
def test_read_state_invalid(content: str | None) -> None:
    if content is not None:
        Path(paths.RELEASE_FILE).write_text(content)

    assert read_state() is None


def test_new_release() -> None:
    assert new_release() is None
    write_state(tag="v9.0.0")
    assert new_release() == release("v9.0.0")
    write_state(version="v1.0.0", tag="v9.0.0")  # checked before an update
    assert new_release() is None


class Fetcher:
    def __init__(self, *answers: list[Release] | Exception) -> None:
        self.answers = list(answers)
        self.calls = 0

    def __call__(self) -> list[Release]:
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_check_saves_the_newest(caplog: pytest.LogCaptureFixture) -> None:
    fetcher = Fetcher([release("v999.0.0")], [release("v999.0.0")])
    check = ReleaseCheck(fetcher)

    with caplog.at_level(logging.INFO):
        check.run(now=5000)
        check.run(now=5000 + CHECK_EVERY)

    assert read_state() == State(VERSION, 5000 + CHECK_EVERY, release("v999.0.0"))
    assert fetcher.calls == 2
    logged = [r.getMessage() for r in caplog.records if "available" in r.getMessage()]
    assert logged == [f"ePiframe v999.0.0 is available: {release('v999.0.0').url}"]


def test_check_nothing_newer(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        ReleaseCheck(Fetcher([release("v0.1.0")])).run(now=5000)

    assert read_state() == State(VERSION, 5000, None)
    assert caplog.records == []


def test_check_once_a_day() -> None:
    write_state(checked=5000)
    fetcher = Fetcher()
    check = ReleaseCheck(fetcher)

    check.run(now=5000 + CHECK_EVERY - 1)

    assert fetcher.calls == 0


@pytest.mark.parametrize(
    ("version", "checked"), [("v1.0.0", 5000.0), (VERSION, 9000.0)]
)
def test_check_after_an_update_or_a_clock_change(version: str, checked: float) -> None:
    write_state(version=version, checked=checked)
    fetcher = Fetcher([])

    ReleaseCheck(fetcher).run(now=5000.5)

    assert fetcher.calls == 1


def test_failed_check_is_retried_later(caplog: pytest.LogCaptureFixture) -> None:
    fetcher = Fetcher(
        requests.ConnectionError("offline"),
        ValueError("Not a list"),
        [release("v999.0.0")],
    )
    check = ReleaseCheck(fetcher)

    check.run(now=1000)
    check.run(now=1000 + RETRY_AFTER - 1)  # too early
    check.run(now=1000 + RETRY_AFTER)
    check.run(now=1000 + 2 * RETRY_AFTER)

    assert fetcher.calls == 3
    assert new_release() == release("v999.0.0")
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings == ["Can't check for a new ePiframe version: offline"]


def test_check_with_the_default_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "time", lambda: 123456.0)

    ReleaseCheck(Fetcher([])).run()

    state = read_state()
    assert state is not None
    assert state.checked == 123456.0
