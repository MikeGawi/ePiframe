// ePiframe WebUI: the "Update Now" button of the Tools page. After the request
// it shows the log of the update (GET data-state) until the update has ended;
// meanwhile the service and the WebUI stop for a while, which only means waiting.
// A new version: the page is reloaded; the same version: the log stays shown.
"use strict";

(function () {
	const POLL = 3000; // ms between the checks
	const LONGEST = 2 * 3600 * 1000; // ms: as the time limit of the update unit
	const box = document.getElementById("update-start");
	if (!box) {
		return;
	}
	const button = document.getElementById("update");
	const hint = box.querySelector(".update-hint");
	const output = box.querySelector(".update-log");

	function show(text) {
		hint.textContent = text;
	}

	function follow() {
		const start = Date.now();
		let seen = false; // the update was seen running
		button.disabled = true;
		button.querySelector(".spinner-border").hidden = false;
		button.querySelector(".bi").hidden = true;
		button.querySelector(".update-label").textContent = "Updating...";
		show("The update runs: the frame stops for a few minutes, keep this page open.");

		function later() {
			if (Date.now() - start > LONGEST) {
				show("The update takes too long: see /var/log/epiframe-update.log on the frame.");
				return;
			}
			window.setTimeout(check, POLL);
		}

		function ended(state) {
			if (state.version !== box.dataset.version) {
				window.location.reload();
				return;
			}
			button.querySelector(".spinner-border").hidden = true;
			button.querySelector(".update-label").textContent = "Update Ended";
			show("ePiframe " + state.version + " still runs: the update didn't install the new version (see its log below).");
		}

		function check() {
			fetch(box.dataset.state, { cache: "no-store" })
				.then(function (response) {
					if (!response.ok) {
						throw new Error(String(response.status));
					}
					return response.json();
				})
				.then(function (state) {
					if (state.log) {
						output.hidden = false;
						output.textContent = state.log;
						output.scrollTop = output.scrollHeight;
					}
					seen = seen || state.running;
					if (seen && !state.running) {
						ended(state);
					} else {
						later();
					}
				}, function () {
					seen = true; // the WebUI is stopped by the update
					show("ePiframe is being updated and restarted, waiting...");
					later();
				});
		}

		later();
	}

	button.addEventListener("htmx:afterRequest", function (event) {
		if (event.detail.successful) {
			follow();
		}
	});
})();
