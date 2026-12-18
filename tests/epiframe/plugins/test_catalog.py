import json
from pathlib import Path

import pytest
import requests
import requests_mock as requests_mock_module

from epiframe.config import paths
from epiframe.plugins.catalog import (
    CATALOG_URL,
    Entry,
    Service,
    parse_catalog,
    parse_entry,
    read_catalog,
)
from epiframe.plugins.network import new_session

ITEM = {
    "name": "calendar_ePiframe",
    "url": "https://github.com/MikeGawi/calendar_ePiframe",
    "author": "MikeGawi",
    "author_url": "https://github.com/MikeGawi",
    "description": "The next events of Google Calendars in a tile",
    "types": ["tile", "action"],
    "services": [
        {"name": "Google Calendar API", "url": "https://x", "key": True, "paid": False}
    ],
    "epiframe": "2.4",
}


def entry(**changes: object) -> Entry:
    found = parse_entry({**ITEM, **changes})
    assert found is not None
    return found


def test_entry() -> None:
    assert entry() == Entry(
        name="calendar_ePiframe",
        url="https://github.com/MikeGawi/calendar_ePiframe",
        owner="MikeGawi",
        repo="calendar_ePiframe",
        author="MikeGawi",
        description="The next events of Google Calendars in a tile",
        types=("tile", "action"),
        services=(Service("Google Calendar API", "https://x", True, False),),
        epiframe="2.4",
    )


@pytest.mark.parametrize(
    "url", ["https://github.com/me/repo/", "https://github.com/me/repo.git"]
)
def test_repository_of_other_addresses(url: str) -> None:
    assert (entry(url=url).owner, entry(url=url).repo) == ("me", "repo")


def test_defaults() -> None:
    found = parse_entry({"name": "x", "url": "https://github.com/me/x"})

    assert found == Entry(
        "x", "https://github.com/me/x", "me", "x", "me", "", (), (), ""
    )


@pytest.mark.parametrize(
    "item",
    [
        ITEM | {"url": "https://gitlab.com/me/x"},
        ITEM | {"url": "http://github.com/me/x"},
        ITEM | {"url": "https://github.com/me/x/tree/main"},
        ITEM | {"name": "calendar-ePiframe"},
        ITEM | {"services": [{"name": "no url"}]},
        {"name": "x"},
        "not an object",
    ],
)
def test_wrong_entries(item: object) -> None:
    assert parse_entry(item) is None


def test_official() -> None:
    assert entry().official
    assert entry(url="https://github.com/mikegawi/x").official
    assert not entry(url="https://github.com/motoxcrazy/Bible_ePiframe").official


def test_unsupported() -> None:
    assert entry().unsupported("2.4.0") == ""
    assert "needs ePiframe 2.4 or newer" in entry().unsupported("2.3.1")


def test_catalog() -> None:
    data = {
        "plugins": [
            ITEM | {"name": "zebra"},
            ITEM,
            ITEM | {"url": "https://github.com/other/calendar_ePiframe"},
            {"name": "broken"},
        ]
    }

    entries = parse_catalog(data)

    assert [(e.name, e.owner) for e in entries] == [
        ("calendar_ePiframe", "MikeGawi"),
        ("zebra", "MikeGawi"),
    ]


@pytest.mark.parametrize("data", [[], {"plugins": {}}, {"other": []}])
def test_wrong_catalog(data: object) -> None:
    assert parse_catalog(data) == []


def test_read_catalog(requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(CATALOG_URL, json={"plugins": [ITEM]}, headers={"ETag": "1"})

    found = read_catalog()

    assert found.entries == [entry()]
    assert found.error == ""
    assert found.fetched is not None
    assert found.find("calendar_ePiframe") == entry()
    assert found.find("other") is None
    kept = json.loads(Path(paths.PLUGIN_CATALOG_FILE).read_text())
    assert kept["etag"] == "1"


def test_kept_catalog_offline(requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(CATALOG_URL, json={"plugins": [ITEM]})
    read_catalog()
    requests_mock.get(CATALOG_URL, exc=requests.ConnectionError("offline"))

    found = read_catalog(new_session(retries=0))

    assert found.entries == [entry()]
    assert "No connection: offline" in found.error


def test_no_catalog_offline(requests_mock: requests_mock_module.Mocker) -> None:
    requests_mock.get(CATALOG_URL, status_code=404)

    found = read_catalog()

    assert (found.entries, found.fetched) == ([], None)
    assert "answered 404" in found.error
