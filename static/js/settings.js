// ePiframe WebUI: the settings forms (templates/_settings_form.html).
// Entries that depend on another one are disabled while they aren't used, the
// buttons with data-confirm ask first, a changed form is marked as not saved
// and leaving the page with its changes asks first.
"use strict";

(function () {
	const form = document.getElementById("settings-form");

	function controllerValue(control) {
		if (control.type === "checkbox") { return control.checked ? "1" : "0"; }
		return control.value;
	}

	// an entry is used when the entry it depends on is used and has the value
	function active(field) {
		const name = field.dataset.dependsOn;
		if (!name) { return true; }
		const control = form.elements[name];
		if (!control) { return true; } // the entry is in another section
		return active(control) && controllerValue(control) === field.dataset.dependsValue;
	}

	function updateDependencies() {
		form.querySelectorAll("[data-depends-on]").forEach(function (field) {
			const used = active(field);
			const entry = field.closest(".setting");
			field.disabled = !used;
			entry.classList.toggle("inactive", !used);
			entry.querySelectorAll(".setting-reset, [data-show-password]").forEach(function (button) {
				button.disabled = !used;
			});
		});
	}

	if (form) {
		let changed = false;
		let submitting = false;
		const unsaved = form.querySelector(".settings-unsaved");

		form.addEventListener("change", function (event) {
			if (event.target.closest(".setting")) {
				changed = true;
				unsaved.hidden = false;
				updateDependencies();
			}
		});
		form.addEventListener("input", function (event) {
			if (event.target.closest(".setting")) {
				changed = true;
				unsaved.hidden = false;
			}
		});
		form.addEventListener("submit", function (event) {
			const message = event.submitter && event.submitter.dataset.confirm;
			if (message && !window.confirm(message)) {
				event.preventDefault();
				return;
			}
			submitting = true;
		});
		// Enter in a field saves (the browser would press the first button: a reset)
		form.addEventListener("keydown", function (event) {
			if (event.key === "Enter" && event.target.matches("input:not([type=checkbox])")) {
				event.preventDefault();
				form.requestSubmit(form.querySelector('button[name="action"][value="save"]'));
			}
		});
		// the values of the section are lost when another page is opened
		window.addEventListener("beforeunload", function (event) {
			if (changed && !submitting) {
				event.preventDefault();
				event.returnValue = ""; // older browsers
			}
		});

		form.querySelectorAll("[data-show-password]").forEach(function (button) {
			button.addEventListener("click", function () {
				const input = document.getElementById(button.dataset.showPassword);
				const shown = input.type === "text";
				input.type = shown ? "password" : "text";
				button.querySelector("i").className = shown ? "bi bi-eye" : "bi bi-eye-slash";
				button.title = shown ? "Show the password" : "Hide the password";
				button.setAttribute("aria-label", button.title);
			});
		});
		updateDependencies();
	}

	// importing a settings file: ask, then send it
	const file = document.getElementById("import-file");
	if (file) {
		file.addEventListener("change", function () {
			if (file.files.length && window.confirm(file.dataset.confirm)) {
				file.form.submit();
			} else {
				file.value = "";
			}
		});
	}
})();
