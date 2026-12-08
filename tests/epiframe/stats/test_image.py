import io
from datetime import datetime

import pytest
from PIL import Image

from epiframe.stats.charts import Chart, ChartMetric
from epiframe.stats.image import (
    HEIGHT,
    NAMES,
    WIDTH,
    caption,
    chart_image,
    columns,
    latest,
    lines,
    number,
    time_labels,
    value_range,
)
from epiframe.stats.store import Period

MONDAY = int(datetime(2026, 12, 7, 13, 22).timestamp())


def metric(name: str, values: list[float | None], unit: str = "") -> ChartMetric:
    return ChartMetric(name, name, unit, values)


def chart(values: dict[str, list[float | None]], period: Period = Period.DAY) -> Chart:
    count = max((len(v) for v in values.values()), default=0)
    units = {"cpu": "%", "temperature": "\N{DEGREE SIGN}C", "memory_used": "MiB"}
    return Chart(
        period,
        10,
        [MONDAY + 10 * i for i in range(count)],
        [metric(name, v, units.get(name, "")) for name, v in values.items()],
    )


def test_columns_average_the_samples_of_a_column() -> None:
    assert columns([1, 3, None, None, 5, None], 3) == [2, None, 5]
    assert columns([1, None, 2], 5) == [1, None, 2]  # fewer values: kept


def test_value_range() -> None:
    assert value_range([metric("cpu", [5, 20, None])], zero=True) == (0, 20)
    assert value_range([metric("t", [40, 45])], zero=False) == (40, 45)
    assert value_range([metric("t", [42, 42])], zero=False) == (41, 43)
    assert value_range([metric("t", [None])], zero=True) == (0, 1)


def test_lines_break_at_gaps() -> None:
    result = lines([0, 10, None, 5], (0, 0, 30, 10), 0, 10)

    assert result == [[(0, 10), (10, 0)], [(30, 5)]]


def test_number() -> None:
    assert (number(212.4), number(0.314), number(-12.5)) == ("212", "0.31", "-12")


@pytest.mark.parametrize(
    ("period", "labels"),
    [
        (Period.DAY, ("Mon 13:22", "Mon 13:22", "Mon 13:22")),
        (Period.WEEK, ("07.12", "07.12", "07.12")),
        (Period.YEAR, ("07.12.26", "07.12.26", "07.12.26")),
    ],
)
def test_time_labels(period: Period, labels: tuple[str, str, str]) -> None:
    assert time_labels([MONDAY, MONDAY + 1, MONDAY + 2], period) == labels


def test_time_labels_without_times() -> None:
    assert time_labels([], Period.DAY) == ("", "", "")


def test_chart_image_is_a_png() -> None:
    data = {name: [1.0, None, 2.0, 3.0] for name in NAMES}
    data["cpu"] = [None, 5.0, None, None]  # a single point: a dot

    image = Image.open(io.BytesIO(chart_image(chart(data))))

    assert (image.format, image.size) == ("PNG", (WIDTH, HEIGHT))


def test_chart_image_without_data() -> None:
    empty = Image.open(io.BytesIO(chart_image(chart({})))).convert("RGB")
    cpu = chart({"cpu": [5.0, 6.0]})
    with_cpu = Image.open(io.BytesIO(chart_image(cpu))).convert("RGB")

    assert empty.size == (WIDTH, HEIGHT)
    # the CPU chart (top left) has a line instead of "No data"
    corner = (0, 0, WIDTH // 2, HEIGHT // 2)
    assert empty.crop(corner).tobytes() != with_cpu.crop(corner).tobytes()


def test_latest() -> None:
    assert latest(metric("cpu", [1, 2, None])) == 2
    assert latest(metric("cpu", [None])) is None
    assert latest(None) is None


def test_caption() -> None:
    values: dict[str, list[float | None]] = {
        "cpu": [7.2],
        "temperature": [45.33],
        "memory_used": [212.4],
        "load1": [0.314, None],
    }

    assert caption(chart(values)) == (
        "Last 24 h \N{MIDDLE DOT} CPU 7 % \N{MIDDLE DOT} 45.3 \N{DEGREE SIGN}C"
        " \N{MIDDLE DOT} 212 MiB \N{MIDDLE DOT} load 0.31"
    )


def test_caption_without_values() -> None:
    assert caption(chart({"cpu": [None]}, Period.WEEK)) == "Last week"
