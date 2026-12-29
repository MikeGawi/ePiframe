// ePiframe WebUI: small helpers for htmx requests and forms (no other libraries).
"use strict";

(function () {
	function toast(message, error) {
		const element = document.createElement("div");
		element.className = "toast align-items-center border-0 text-bg-" + (error ? "danger" : "success");
		element.setAttribute("role", error ? "alert" : "status");
		element.innerHTML = '<div class="d-flex"><div class="toast-body"></div>' +
			'<button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button></div>';
		element.querySelector(".toast-body").textContent = message;
		document.getElementById("toasts").append(element);
		element.addEventListener("hidden.bs.toast", function () { element.remove(); });
		bootstrap.Toast.getOrCreateInstance(element).show();
	}

	function errorText(xhr) {
		try {
			return JSON.parse(xhr.responseText).error || xhr.statusText;
		} catch (ignored) {
			return xhr.statusText || "No connection to the frame!";
		}
	}

	// an element with data-done="..." shows the text after its request succeeded
	document.addEventListener("htmx:afterRequest", function (event) {
		const done = event.detail.elt.dataset.done;
		if (done && event.detail.successful) {
			toast(done, false);
		}
	});

	// requests of buttons and forms report their errors (polled parts stay quiet)
	document.addEventListener("htmx:responseError", function (event) {
		const xhr = event.detail.xhr;
		if (event.detail.elt.matches("button, form") && !xhr.getResponseHeader("HX-Redirect")) {
			toast(errorText(xhr), true);
		}
	});

	// a button with data-confirm="question?" sends its form only after a yes
	// (capture: before the form's own submit listeners)
	document.addEventListener("submit", function (event) {
		const message = event.submitter && event.submitter.dataset.confirm;
		if (message && !window.confirm(message)) {
			event.preventDefault();
			event.stopPropagation();
		}
	}, true);

	// the button back to the top shows once a long page is scrolled down
	const toTop = document.getElementById("to-top");
	if (toTop) {
		const shown = function () { toTop.hidden = window.scrollY < 400; };
		window.addEventListener("scroll", shown, { passive: true });
		shown();
		toTop.addEventListener("click", function () {
			const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
			window.scrollTo({ top: 0, behavior: still ? "auto" : "smooth" });
			document.getElementById("content").focus({ preventScroll: true });
		});
	}

	// highlight the upload zone while a file is dragged over it
	document.addEventListener("dragenter", function (event) {
		const zone = event.target.closest && event.target.closest(".drop-zone");
		if (zone) { zone.classList.add("dragging"); }
	});
	["dragleave", "drop"].forEach(function (name) {
		document.addEventListener(name, function (event) {
			const zone = event.target.closest && event.target.closest(".drop-zone");
			if (zone) { zone.classList.remove("dragging"); }
		});
	});
})();
