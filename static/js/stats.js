// ePiframe WebUI: the stats page. Draws the metrics of /api/get_stats with uPlot.
// The choices are kept in the address (?metrics=...&period=...), the chart of the
// last 24 hours is refreshed every minute.
"use strict";

(function () {
	const REFRESH = 60 * 1000;
	const HEIGHT = 320;
	const SMALL_HEIGHT = 240;
	// time axis labels (24-hour clock, day.month): uPlot's table of
	// [smallest step, label, label at a new year, month, day, hour, minute, second, mode]
	const TIME_LABELS = [
		[3600 * 24 * 365, "{YYYY}", null, null, null, null, null, null, 1],
		[3600 * 24 * 28, "{MMM}", "\n{YYYY}", null, null, null, null, null, 1],
		[3600 * 24, "{D}.{M}", "\n{YYYY}", null, null, null, null, null, 1],
		[3600, "{HH}:{mm}", "\n{D}.{M}.{YYYY}", null, "\n{D}.{M}", null, null, null, 1],
		[60, "{HH}:{mm}", "\n{D}.{M}.{YYYY}", null, "\n{D}.{M}", null, null, null, 1],
	];
	const TIME_VALUE = "{D}.{M}.{YYYY} {HH}:{mm}";

	const form = document.getElementById("stats-filters");
	const chart = document.getElementById("stats-chart");
	const title = document.getElementById("stats-title");
	const loading = document.getElementById("stats-loading");
	const empty = document.getElementById("stats-empty");
	const failure = document.getElementById("stats-error");
	const summary = document.getElementById("stats-summary");
	// like the numbers of the status bar: a decimal point, no thousands separator
	const number = new Intl.NumberFormat("en-US", {maximumFractionDigits: 2, useGrouping: false});

	let plot = null;
	let request = 0; // only the answer to the last request is drawn

	// the times of the photo changes: single points (one per change), not samples
	function single(data) {
		return data.metrics.every(function (metric) { return metric.name.startsWith("photo_"); });
	}

	function css(name) {
		return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
	}

	function withUnit(value, unit) {
		return value == null ? "–" : number.format(value) + (unit ? " " + unit : "");
	}

	function chosen(name) {
		return form.querySelector('input[name="' + name + '"]:checked');
	}

	function choose(name, value) {
		const input = Array.from(form.querySelectorAll('input[name="' + name + '"]'))
			.find(function (element) { return element.value === value; });
		if (input) { input.checked = true; }
	}

	function show(element) {
		[loading, empty, failure].forEach(function (message) { message.hidden = message !== element; });
		chart.hidden = element !== null;
		summary.hidden = element !== null;
	}

	// the unit of the y axis: the one of every metric, none if they differ
	function commonUnit(metrics) {
		const units = new Set(metrics.map(function (metric) { return metric.unit; }));
		return units.size === 1 ? metrics[0].unit : "";
	}

	function axisSize(self, values, index, cycle) {
		const axis = self.axes[index];
		if (cycle > 1) { return axis._size; }
		const longest = (values || []).reduce(function (a, b) { return b.length > a.length ? b : a; }, "");
		self.ctx.font = axis.font[0];
		return Math.ceil(axis.ticks.size + axis.gap + self.ctx.measureText(longest).width / devicePixelRatio) + 4;
	}

	function options(data, unit, width) {
		const font = "12px " + getComputedStyle(document.body).fontFamily;
		const text = css("--bs-secondary-color");
		const grid = {stroke: css("--bs-border-color"), width: 1};
		const axis = {stroke: text, font: font, labelFont: font, grid: grid, ticks: grid};
		return {
			width: width,
			height: chart.clientWidth < 576 ? SMALL_HEIGHT : HEIGHT,
			cursor: {points: {size: 8}},
			scales: {
				x: {time: true},
				// from zero, unless something is below it
				y: {range: function (self, min, max) {
					return uPlot.rangeNum(Math.min(0, min), max > min ? max : min + 1, 0.1, true);
				}},
			},
			series: [{value: TIME_VALUE}].concat(data.metrics.map(function (metric, index) {
				return {
					label: metric.label,
					stroke: css("--epf-chart-" + (index + 1)),
					width: 2,
					points: {show: single(data), size: 6, fill: css("--epf-chart-" + (index + 1))},
					value: function (self, value) { return withUnit(value, metric.unit); },
				};
			})),
			axes: [
				Object.assign({values: TIME_LABELS}, axis),
				Object.assign({label: unit, size: axisSize, values: function (self, splits) {
					return splits.map(function (split) { return number.format(split); });
				}}, axis),
			],
		};
	}

	// the rows of uPlot: times and the values of every metric; a gap in the times
	// (the service was not running) gets a point without values, so no line
	// is drawn over it
	function rows(data) {
		const gap = single(data) ? Infinity : 3 * data.step;
		const result = [[]].concat(data.metrics.map(function () { return []; }));
		data.time.forEach(function (time, point) {
			if (point && time - data.time[point - 1] > gap) {
				result[0].push(data.time[point - 1] + data.step);
				data.metrics.forEach(function (metric, index) { result[index + 1].push(null); });
			}
			result[0].push(time);
			data.metrics.forEach(function (metric, index) { result[index + 1].push(metric.values[point]); });
		});
		return result;
	}

	function summaryRow(metric, index) {
		const values = metric.values.filter(function (value) { return value != null; });
		const row = document.createElement("tr");
		const name = document.createElement("th");
		name.scope = "row";
		name.className = "fw-medium";
		const key = document.createElement("span");
		key.className = "stats-key me-2";
		key.style.background = "var(--epf-chart-" + (index + 1) + ")";
		name.append(key, metric.label);
		row.append(name);
		const total = values.reduce(function (sum, value) { return sum + value; }, 0);
		const cells = values.length ? [
			values[values.length - 1], Math.min.apply(null, values), total / values.length, Math.max.apply(null, values),
		] : [null, null, null, null];
		cells.forEach(function (value) {
			const cell = document.createElement("td");
			cell.className = "text-end";
			cell.textContent = withUnit(value, metric.unit);
			row.append(cell);
		});
		return row;
	}

	function draw(data) {
		const measured = data.metrics.some(function (metric) {
			return metric.values.some(function (value) { return value != null; });
		});
		if (!data.time.length || !measured) {
			if (plot) { plot.destroy(); plot = null; }
			show(empty);
			return;
		}
		show(null);
		const key = data.metrics.map(function (metric) { return metric.name; }).join() + "/" + data.period;
		if (plot && plot.key === key) {
			plot.setData(rows(data)); // a refresh: same series, keeps the hidden ones hidden
		} else {
			if (plot) { plot.destroy(); }
			plot = new uPlot(options(data, commonUnit(data.metrics), chart.clientWidth), rows(data), chart);
			plot.key = key;
		}
		summary.querySelector("tbody").replaceChildren.apply(
			summary.querySelector("tbody"), data.metrics.map(summaryRow)
		);
	}

	function load(quiet) {
		const metrics = chosen("metrics");
		const period = chosen("period");
		title.textContent = metrics.labels[0].textContent + " · " + period.labels[0].textContent;
		const id = ++request;
		if (!quiet) { show(loading); }
		const query = new URLSearchParams({metrics: metrics.value, period: period.value});
		fetch(chart.dataset.url + "?" + query, {headers: {Accept: "application/json"}})
			.then(function (response) {
				if (response.status === 401) { location.reload(); } // the login page
				return response.json().then(function (data) {
					if (!response.ok) { throw new Error(data.error || response.statusText); }
					return data;
				});
			})
			.then(function (data) { if (id === request) { draw(data); } })
			.catch(function (error) {
				if (id !== request || quiet) { return; }
				failure.textContent = "Could not load the statistics: " + error.message;
				show(failure);
			});
	}

	form.addEventListener("change", function () {
		const query = new URLSearchParams({metrics: chosen("metrics").value, period: chosen("period").value});
		history.replaceState(null, "", "?" + query);
		load(false);
	});

	new ResizeObserver(function () {
		if (plot && chart.clientWidth) {
			plot.setSize({width: chart.clientWidth, height: chart.clientWidth < 576 ? SMALL_HEIGHT : HEIGHT});
		}
	}).observe(chart);

	setInterval(function () {
		if (!document.hidden && chosen("period").value === "day") { load(true); }
	}, REFRESH);

	const address = new URLSearchParams(location.search);
	choose("metrics", address.get("metrics"));
	choose("period", address.get("period"));
	load(false);
})();
