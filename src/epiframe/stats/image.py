"""The statistics as one picture (the Telegram bot's ``/stats``).

Four charts in an 800x600 PNG drawn with Pillow (light background, the colours
of the WebUI *Stats* page): CPU usage, temperature, used memory and load. A day
has 8640 samples, more than the pixels of a chart: each pixel column shows the
average of its samples, and missing samples leave a gap in the line.
"""

import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

from epiframe.stats.charts import Chart, ChartMetric
from epiframe.stats.metrics import TEMPERATURE
from epiframe.stats.store import Period

WIDTH, HEIGHT = 800, 600
HEADER = 36  # the title line of the picture
PADDING = 12  # around each chart
LABELS = 52  # left of a plot: the values
FOOTER = 22  # below a plot: the times
TITLE = 26  # above a plot: the name and the legend
LINE = 2
FONT_SIZE = 14
TITLE_SIZE = 18

BACKGROUND = "#ffffff"
GRID = "#d5dbe1"
TEXT = "#212529"
MUTED = "#6c757d"
COLORS = ("#0d9488", "#f47230", "#257de0", "#f2a600")  # --epf-chart-1..4

PERIOD_TEXT = {
    Period.DAY: "Last 24 h",
    Period.WEEK: "Last week",
    Period.MONTH: "Last month",
    Period.YEAR: "Last year",
}
# time labels below a chart: the day and the hour for a day, dates for longer
# periods (the first and the last label of a day are 24 hours apart)
TIME_FORMAT = {Period.DAY: "%a %H:%M", Period.YEAR: "%d.%m.%y"}
DATE_FORMAT = "%d.%m"

Point = tuple[float, float]
Box = tuple[int, int, int, int]  # left, top, right, bottom


@dataclass(frozen=True)
class Panel:
    title: str
    names: tuple[str, ...]
    legend: tuple[str, ...] = ()  # one per metric, for several lines
    zero: bool = True  # the value axis starts at 0


PANELS = (
    Panel("CPU usage", ("cpu",)),
    Panel("Temperature", (TEMPERATURE,), zero=False),
    Panel("Used memory", ("memory_used",)),
    Panel("Load", ("load1", "load5", "load15"), ("1 min", "5 min", "15 min")),
)
# the metrics read for the picture
NAMES = tuple(name for panel in PANELS for name in panel.names)


def font(size: int = FONT_SIZE) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Pillow's own font (scalable where Pillow has FreeType)."""
    return ImageFont.load_default(size)


def average(values: Sequence[float | None]) -> float | None:
    """The average of the measured values (``None`` without one)."""
    known = [value for value in values if value is not None]
    return sum(known) / len(known) if known else None


def columns(values: Sequence[float | None], width: int) -> list[float | None]:
    """``values`` in ``width`` columns: the average of the values of each column
    (``None`` for a column without values); fewer values keep their number."""
    count = len(values)
    if count <= width:
        return list(values)
    return [
        average(values[c * count // width : (c + 1) * count // width])
        for c in range(width)
    ]


def measured(metrics: Sequence[ChartMetric]) -> list[float]:
    """The measured values of ``metrics``."""
    return [value for metric in metrics for value in metric.values if value is not None]


def value_range(metrics: Sequence[ChartMetric], zero: bool) -> tuple[float, float]:
    """The lowest and highest value of the axis (``(0, 1)`` without values)."""
    known = measured(metrics)
    if not known:
        return 0.0, 1.0
    low, high = min([*known, 0.0]) if zero else min(known), max(known)
    if high == low:
        return low - 1, high + 1
    return low, high


def lines(
    values: Sequence[float | None], box: Box, low: float, high: float
) -> list[list[Point]]:
    """The polylines of ``values`` in ``box`` (a gap ends a line)."""
    left, top, right, bottom = box
    step = (right - left) / max(len(values) - 1, 1)
    result: list[list[Point]] = [[]]
    for index, value in enumerate(values):
        if value is None:
            result.append([])
            continue
        y = bottom - (value - low) / (high - low) * (bottom - top)
        result[-1].append((left + index * step, y))
    return [line for line in result if line]


def number(value: float) -> str:
    """A value label: no decimals for big values, two for small ones."""
    return f"{value:.0f}" if abs(value) >= 10 else f"{value:.2f}"


def time_labels(times: Sequence[int], period: Period) -> tuple[str, str, str]:
    """The first, the middle and the last time of the chart."""
    if not times:
        return "", "", ""
    pattern = TIME_FORMAT.get(period, DATE_FORMAT)
    first, middle, last = (
        datetime.fromtimestamp(times[i]).strftime(pattern)
        for i in (0, len(times) // 2, -1)
    )
    return first, middle, last


class Picture:
    """The picture of ``chart`` (see :func:`chart_image`)."""

    def __init__(self, chart: Chart) -> None:
        self.chart = chart
        self.metrics = {metric.name: metric for metric in chart.metrics}
        self.image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
        self.draw = ImageDraw.Draw(self.image)
        self.font = font()

    def render(self) -> bytes:
        title = f"ePiframe statistics - {PERIOD_TEXT[self.chart.period]}"
        self.draw.text((PADDING, PADDING), title, fill=TEXT, font=font(TITLE_SIZE))
        width, height = WIDTH // 2, (HEIGHT - HEADER) // 2
        for index, panel in enumerate(PANELS):
            left = (index % 2) * width
            top = HEADER + (index // 2) * height
            self.panel(panel, (left, top, left + width, top + height))
        output = io.BytesIO()
        self.image.save(output, format="PNG", optimize=True)
        return output.getvalue()

    def panel(self, panel: Panel, box: Box) -> None:
        left, top, right, bottom = box
        metrics = [self.metrics[name] for name in panel.names if name in self.metrics]
        self.title(panel, metrics, box)
        plot = (
            left + PADDING + LABELS,
            top + PADDING + TITLE,
            right - PADDING,
            bottom - PADDING - FOOTER,
        )
        low, high = value_range(metrics, panel.zero)
        self.frame(plot, low, high)
        if not measured(metrics):
            self.centered(plot, "No data")
            return
        for color, metric in zip(COLORS, metrics, strict=False):
            self.plot(metric, plot, (low, high), color)

    def title(self, panel: Panel, metrics: Sequence[ChartMetric], box: Box) -> None:
        """The name of the chart (with the unit) and the legend of its lines."""
        left, top, right, _bottom = box
        unit = metrics[0].unit if metrics else ""
        title = f"{panel.title} ({unit})" if unit else panel.title
        self.draw.text(
            (left + PADDING, top + PADDING), title, fill=TEXT, font=self.font
        )
        self.legend(panel, right - PADDING, top + PADDING)

    def plot(
        self, metric: ChartMetric, plot: Box, scale: tuple[float, float], color: str
    ) -> None:
        """The line of ``metric`` (a dot for a single value between gaps)."""
        width = plot[2] - plot[0]
        for line in lines(columns(metric.values, width), plot, *scale):
            if len(line) == 1:
                x, y = line[0]
                self.draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill=color)
            else:
                self.draw.line(line, fill=color, width=LINE, joint="curve")

    def legend(self, panel: Panel, right: int, top: int) -> None:
        """The names of the lines, right-aligned, in their colours."""
        x = right
        for color, text in reversed(list(zip(COLORS, panel.legend, strict=False))):
            x -= int(self.draw.textlength(text, font=self.font))
            self.draw.text((x, top), text, fill=color, font=self.font)
            x -= PADDING

    def frame(self, plot: Box, low: float, high: float) -> None:
        """The grid, the value labels and the time labels of a plot."""
        left, top, right, bottom = plot
        middle = (top + bottom) / 2
        for y in (top, middle, bottom):
            self.draw.line(((left, y), (right, y)), fill=GRID, width=1)
        labels = ((top, high), (middle, (low + high) / 2), (bottom, low))
        for y, value in labels:
            text = number(value)
            x = left - 6 - self.draw.textlength(text, font=self.font)
            self.draw.text((x, y), text, fill=MUTED, font=self.font, anchor="lm")
        first, center, last = time_labels(self.chart.time, self.chart.period)
        self.draw.text((left, bottom + 4), first, fill=MUTED, font=self.font)
        self.draw.text(
            ((left + right) / 2, bottom + 4),
            center,
            fill=MUTED,
            font=self.font,
            anchor="ma",
        )
        self.draw.text(
            (right, bottom + 4), last, fill=MUTED, font=self.font, anchor="ra"
        )

    def centered(self, plot: Box, text: str) -> None:
        left, top, right, bottom = plot
        center = ((left + right) / 2, (top + bottom) / 2)
        self.draw.text(center, text, fill=MUTED, font=self.font, anchor="mm")


def chart_image(chart: Chart) -> bytes:
    """The PNG picture of ``chart`` (the metrics of :data:`NAMES`)."""
    return Picture(chart).render()


def latest(metric: ChartMetric | None) -> float | None:
    """The last measured value of ``metric``."""
    if metric is None:
        return None
    return next((v for v in reversed(metric.values) if v is not None), None)


def caption(chart: Chart) -> str:
    """``Last 24 h · CPU 7 % · 45.3 °C · 212 MiB · load 0.31`` (the latest values;
    metrics without one are left out)."""
    metrics = {metric.name: metric for metric in chart.metrics}
    parts = [PERIOD_TEXT[chart.period]]
    formats = (
        ("cpu", "CPU {:.0f} %"),
        (
            TEMPERATURE,
            "{:.1f} " + (metrics[TEMPERATURE].unit if TEMPERATURE in metrics else ""),
        ),
        ("memory_used", "{:.0f} MiB"),
        ("load1", "load {:.2f}"),
    )
    for name, pattern in formats:
        value = latest(metrics.get(name))
        if value is not None:
            parts.append(pattern.format(value))
    return " \N{MIDDLE DOT} ".join(parts)
