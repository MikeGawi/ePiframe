// ePiframe WebUI: the Users page (templates/users.html), the copy button of a new API key.
"use strict";

(function () {
	const button = document.getElementById("new-key-copy");
	if (!button) { return; }
	const key = document.getElementById("new-key");
	const icon = button.querySelector("i");
	function copied() { icon.className = "bi bi-clipboard-check"; }
	button.addEventListener("click", function () {
		key.select();
		if (navigator.clipboard && window.isSecureContext) {
			navigator.clipboard.writeText(key.value).then(copied);
		} else if (document.execCommand("copy")) { // plain http on the local network: the old way
			copied();
		}
	});
})();
