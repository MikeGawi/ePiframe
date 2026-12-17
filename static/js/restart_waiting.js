// ePiframe WebUI: the "Restart now" button of the plugin pages
// (templates/_restart_waiting.html). After the restart request it waits until
// the service answers without the banner (the new service loaded the plugins),
// then reloads the page.
"use strict";

(function () {
	const POLL = 2000; // ms between the checks
	const LONGEST = 180000; // ms: then the hint to reload later
	const button = document.getElementById("restart-now");
	if (!button) {
		return;
	}

	function restarted(text) {
		return text !== "" && !text.includes('id="restart-waiting"');
	}

	function wait() {
		const start = Date.now();
		button.disabled = true;
		button.querySelector(".spinner-border").hidden = false;
		button.querySelector(".bi").hidden = true;
		button.querySelector(".restart-label").textContent = "Restarting...";

		function later() {
			if (Date.now() - start > LONGEST) {
				document.getElementById("restart-late").hidden = false;
				return;
			}
			window.setTimeout(check, POLL);
		}

		function check() {
			fetch(button.dataset.poll, { cache: "no-store" })
				.then(function (response) { return response.ok ? response.text() : ""; })
				.then(function (text) {
					if (restarted(text)) {
						window.location.reload();
					} else {
						later();
					}
				}, later);
		}

		later();
	}

	button.addEventListener("htmx:afterRequest", function (event) {
		// status 0: the connection broke, the service stopped while answering
		if (event.detail.successful || event.detail.xhr.status === 0) {
			wait();
		}
	});
})();
