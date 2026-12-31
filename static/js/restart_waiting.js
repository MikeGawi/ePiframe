// ePiframe WebUI: the "Restart now" button of the plugin pages
// (templates/_restart_waiting.html). After the restart request it waits until
// the service answers without the banner (the new service loaded the plugins),
// then reloads the page. After an install, an update or a removal the banner
// counts down and restarts by itself; "Later" stops it (so does leaving the
// page).
"use strict";

(function () {
	const POLL = 2000; // ms between the checks
	const LONGEST = 180000; // ms: then the hint to reload later
	const button = document.getElementById("restart-now");
	if (!button) {
		return;
	}
	const countdown = document.getElementById("restart-countdown");
	const laterButton = document.getElementById("restart-later");
	let timer = null;

	function restarted(text) {
		return text !== "" && !text.includes('id="restart-waiting"');
	}

	function stopCountdown() {
		if (timer !== null) {
			window.clearInterval(timer);
			timer = null;
		}
		if (countdown) {
			countdown.hidden = true;
		}
		if (laterButton) {
			laterButton.hidden = true;
		}
	}

	function wait() {
		const start = Date.now();
		stopCountdown();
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

	// the countdown's own request: no question, the page asked it already
	function restartNow() {
		const token = document.querySelector('meta[name="csrf-token"]');
		fetch(button.getAttribute("hx-post"), {
			method: "POST",
			headers: token ? { "X-CSRFToken": token.content } : {},
		}).then(function (response) {
			if (response.ok) {
				wait();
			} else {
				stopCountdown();
				document.getElementById("restart-failed").hidden = false;
			}
		}, wait); // the connection broke: the service stopped while answering
	}

	button.addEventListener("htmx:afterRequest", function (event) {
		// status 0: the connection broke, the service stopped while answering
		if (event.detail.successful || event.detail.xhr.status === 0) {
			wait();
		}
	});

	if (countdown) {
		const seconds = countdown.querySelector(".restart-seconds");
		let left = Number(countdown.dataset.seconds);
		timer = window.setInterval(function () {
			left -= 1;
			seconds.textContent = String(left);
			if (left <= 0) {
				stopCountdown();
				restartNow();
			}
		}, 1000);
		laterButton.addEventListener("click", stopCountdown);
		// the question of Restart now stops the countdown meanwhile
		button.addEventListener("htmx:confirm", stopCountdown);
	}
})();
