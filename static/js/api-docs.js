// ePiframe WebUI: the API docs pages (templates/_rapidoc.html). Gives RapiDoc the
// colours and fonts of the WebUI, puts the key of a logged-in user into "Try" and
// runs the show/copy buttons of the key. Loaded before rapidoc-min.js.
"use strict";

(function () {
	const doc = document.getElementById("api-doc");
	const style = getComputedStyle(document.documentElement);
	const css = function (name) { return style.getPropertyValue(name).trim(); };
	const colours = {
		"bg-color": "--bs-body-bg",
		"text-color": "--bs-body-color",
		"primary-color": "--epf-accent",
		"nav-bg-color": "--bs-tertiary-bg",
		"nav-text-color": "--bs-body-color",
		"nav-hover-bg-color": "--bs-body-bg",
		"nav-hover-text-color": "--bs-body-color",
		"nav-accent-color": "--epf-accent",
		"header-color": "--bs-tertiary-bg",
	};
	Object.keys(colours).forEach(function (attribute) { doc.setAttribute(attribute, css(colours[attribute])); });
	doc.setAttribute("regular-font", css("--bs-body-font-family"));
	doc.setAttribute("mono-font", css("--bs-font-monospace"));
	doc.setAttribute("server-url", location.origin);
	doc.setAttribute("default-api-server", location.origin);

	// "Try" sends the key of the logged-in user (others enter theirs in Authentication)
	if (doc.dataset.apiKey) {
		doc.addEventListener("spec-loaded", function () { doc.setApiKey(doc.dataset.apiKeyScheme, doc.dataset.apiKey); });
	}

	// the key box of the WebUI page
	const key = document.getElementById("api-key");
	if (!key) { return; }
	document.getElementById("api-key-show").addEventListener("click", function () {
		const shown = key.type === "text";
		key.type = shown ? "password" : "text";
		this.querySelector("i").className = shown ? "bi bi-eye" : "bi bi-eye-slash";
	});
	document.getElementById("api-key-copy").addEventListener("click", function () {
		const button = this;
		function copied() {
			button.querySelector("i").className = "bi bi-clipboard-check";
			setTimeout(function () { button.querySelector("i").className = "bi bi-clipboard"; }, 1500);
		}
		if (navigator.clipboard && window.isSecureContext) {
			navigator.clipboard.writeText(key.value).then(copied);
		} else { // plain http on the local network: the old way
			const type = key.type;
			key.type = "text";
			key.select();
			document.execCommand("copy");
			key.type = type;
			key.setSelectionRange(0, 0);
			copied();
		}
	});
})();
