// ePiframe WebUI: the API docs pages (templates/_rapidoc.html). Gives RapiDoc the
// colours and fonts of the WebUI and lets "Try" use the login of the WebUI. Loaded
// before rapidoc-min.js.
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

	// "Try" is logged in by the session cookie: its changes need the CSRF token of the session
	const token = document.querySelector('meta[name="csrf-token"]');
	doc.addEventListener("before-try", function (event) {
		event.detail.request.headers.set("X-CSRFToken", token.content);
	});
})();
