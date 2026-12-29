from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import requests
import requests_mock

from epiframe.photos import places
from epiframe.photos.index import PhotoIndex
from epiframe.photos.places import (
    INTERVAL,
    URL,
    USER_AGENT,
    PlaceNames,
    place_name,
)

ANSWER = {
    "address": {
        "suburb": "Stare Miasto",
        "city": "Kraków",
        "state": "województwo małopolskie",
        "country": "Polska",
    }
}


@pytest.fixture
def index(tmp_path: Path) -> Iterator[PhotoIndex]:
    with PhotoIndex(tmp_path / "photos.db") as photo_index:
        yield photo_index


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(PlaceNames, "_last", -INTERVAL)


@pytest.mark.parametrize(
    ("data", "name"),
    [
        (ANSWER, "Kraków, Polska"),
        (
            {"address": {"village": "Zakopane", "city": "x", "country": "PL"}},
            "Zakopane, PL",
        ),
        ({"address": {"county": "powiat", "country": "Polska"}}, "powiat, Polska"),
        ({"address": {"country": "Polska"}}, "Polska"),
        ({"address": {"city": "Monaco", "country": "Monaco"}}, "Monaco"),
        ({"address": {}}, ""),
        ({"error": "Unable to geocode"}, ""),
        ([], ""),
    ],
)
def test_place_name(data: Any, name: str) -> None:
    assert place_name(data) == name


def test_unexpected_answer() -> None:
    with pytest.raises(ValueError, match="Unexpected answer"):
        place_name({"address": "Kraków"})


def test_name_is_asked_once(index: PhotoIndex) -> None:
    names = PlaceNames(index, "pl")

    with requests_mock.Mocker() as mocker:
        mocker.get(URL, json=ANSWER)
        assert names.name(50.06143, 19.93658) == "Kraków, Polska"
        assert names.name(50.0612, 19.9369) == "Kraków, Polska"  # the same 100 m

    assert mocker.call_count == 1
    request = mocker.request_history[0]
    assert request.qs == {
        "format": ["jsonv2"],
        "lat": ["50.061"],
        "lon": ["19.937"],
        "zoom": ["14"],
        "addressdetails": ["1"],
        "accept-language": ["pl"],
    }
    assert request.headers["User-Agent"] == USER_AGENT
    assert index.place(50061, 19937, "pl") == "Kraków, Polska"


def test_each_language_is_asked(index: PhotoIndex) -> None:
    index.set_place(50061, 19937, "pl", "Kraków, Polska")

    with requests_mock.Mocker() as mocker:
        mocker.get(URL, json={"address": {"city": "Cracow", "country": "Poland"}})
        assert PlaceNames(index, "en").name(50.061, 19.937) == "Cracow, Poland"


def test_no_place_is_kept(index: PhotoIndex) -> None:
    with requests_mock.Mocker() as mocker:
        mocker.get(URL, json={"error": "Unable to geocode"})
        assert PlaceNames(index, "en").name(54.5, 18.9) == ""

    assert index.place(54500, 18900, "en") == ""


@pytest.mark.parametrize(
    "answer",
    [
        {"status_code": 429},
        {"exc": requests.ConnectionError("offline")},
        {"text": "not json"},
        {"json": {"address": "x"}},
    ],
)
def test_failure_is_not_kept(
    index: PhotoIndex, answer: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    with requests_mock.Mocker() as mocker:
        mocker.get(URL, **answer)
        assert PlaceNames(index, "en").name(50.061, 19.937) == ""

    assert index.place(50061, 19937, "en") is None
    assert "The place of the photo couldn't be found" in caplog.text


def test_one_request_a_second(index: PhotoIndex) -> None:
    names = PlaceNames(index, "en")
    times = iter([100.0, 100.0, 100.4, 101.0])
    names.clock = lambda: next(times)
    waits: list[float] = []
    names.sleep = waits.append

    with requests_mock.Mocker() as mocker:
        mocker.get(URL, json=ANSWER)
        names.name(50.0, 19.0)
        names.name(51.0, 19.0)

    assert waits == [pytest.approx(0.6)]
    assert places.PlaceNames._last == 101.0
