// Plugins -> Install: search and filter the plugin list in the browser (like the
// catalog site). Each plugin has its data in data-* attributes
// (epiframe.web.installer_page.Row); the filters are kept in the address, so the
// page after an install or a removal shows the same list. Without JavaScript
// the form stays hidden and every plugin is listed.
"use strict";

(() => {
	const form = document.getElementById("plugin-filters");
	const list = document.getElementById("plugin-list");
	if (!form || !list) {
		return;
	}
	const none = document.getElementById("plugin-none");
	const count = document.getElementById("plugin-count");
	const items = [...list.children];
	const FIELDS = ["q", "type", "services", "state", "all"];

	const field = (name) => form.elements.namedItem(name);
	const words = (text) => (text || "").split(" ").filter(Boolean);

	function value(name) {
		const input = field(name);
		if (input.type === "checkbox") {
			return input.checked ? "1" : "";
		}
		return input.value.trim();
	}

	function matches(item, filters) {
		const data = item.dataset;
		return (
			filters.q.toLowerCase().split(/\s+/).every((word) => data.search.includes(word)) &&
			(!filters.type || words(data.types).includes(filters.type)) &&
			(!filters.services || words(data.services).includes(filters.services)) &&
			(!filters.state || (filters.state === "installed") === (data.installed === "1")) &&
			// an installed plugin is listed even when it needs a newer ePiframe
			(filters.all || data.supported === "1" || data.installed === "1")
		);
	}

	function remember(filters) {
		const params = new URLSearchParams();
		for (const name of FIELDS) {
			if (filters[name]) {
				params.set(name, filters[name]);
			}
		}
		const query = params.toString();
		history.replaceState(null, "", query ? `?${query}` : location.pathname);
	}

	function render() {
		const filters = Object.fromEntries(FIELDS.map((name) => [name, value(name)]));
		let shown = 0;
		for (const item of items) {
			const visible = matches(item, filters);
			item.hidden = !visible;
			shown += visible ? 1 : 0;
		}
		none.hidden = shown > 0;
		count.textContent =
			shown === items.length ? `${items.length} plugins` : `${shown} of ${items.length} plugins`;
		remember(filters);
	}

	function restore() {
		const params = new URLSearchParams(location.search);
		for (const name of FIELDS) {
			const wanted = params.get(name);
			const input = field(name);
			if (wanted === null) {
				continue;
			}
			if (input.type === "checkbox") {
				input.checked = wanted === "1";
			} else if (input.tagName !== "SELECT" || [...input.options].some((option) => option.value === wanted)) {
				input.value = wanted;
			}
		}
	}

	restore();
	form.hidden = false;
	form.addEventListener("input", render);
	form.addEventListener("change", render);
	form.addEventListener("submit", (event) => event.preventDefault());
	form.addEventListener("reset", () => setTimeout(render)); // after the browser cleared it
	// the forms of the buttons post to "": keep the filters in the address after the redirect
	for (const button of list.querySelectorAll("form")) {
		button.addEventListener("submit", () => {
			button.action = location.search;
		});
	}
	render();
})();
