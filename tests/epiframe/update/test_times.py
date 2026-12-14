import logging

import pytest

from epiframe.update.times import Step, StepTimes, read_times


def test_times_are_logged_and_read(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="epiframe")
    times = StepTimes()
    times.seconds = {Step.GETTING: 2.14, Step.CONVERSION: 7.3}

    times.log()

    assert caplog.messages == ["Times: getting 2.1 s, conversion 7.3 s"]
    assert read_times(caplog.messages[0]) == {"getting": 2.1, "conversion": 7.3}


def test_measure() -> None:
    times = StepTimes()

    with times.measure(Step.GETTING):
        pass
    with pytest.raises(ValueError, match="broken"), times.measure(Step.CONVERSION):
        raise ValueError("broken")

    assert list(times.seconds) == [Step.GETTING]
    assert 0 <= times.seconds[Step.GETTING] < 1


@pytest.mark.parametrize(
    "message", ["", "Done in 9 s", "Photo Times: getting 2.1 s", "Times: other 1.0 s"]
)
def test_other_messages(message: str) -> None:
    assert read_times(message) == {}
