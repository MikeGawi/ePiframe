from datetime import datetime, timedelta

import pytest

from epiframe.service.hold import FOREVER, hold_end

NOW = datetime(2026, 12, 11, 12, 30).astimezone()


@pytest.mark.parametrize(
    ("text", "end"),
    [
        ("", FOREVER),
        ("2h", NOW + timedelta(hours=2)),
        ("90 min", NOW + timedelta(minutes=90)),
        ("1D 12h", NOW + timedelta(days=1, hours=12)),
        ("18:00", NOW.replace(hour=18, minute=0)),
        ("7:15", NOW.replace(day=12, hour=7, minute=15)),
        ("tomorrow", NOW.replace(day=12, hour=0, minute=0)),
    ],
)
def test_hold_end(text: str, end: datetime) -> None:
    assert hold_end(text, NOW) == end


@pytest.mark.parametrize("text", ["2", "0h", "25:00", "soon", "h", "-2h", "1:2:3"])
def test_wrong_end(text: str) -> None:
    with pytest.raises(ValueError, match=r"Not a time|does not match|unconverted"):
        hold_end(text, NOW)
