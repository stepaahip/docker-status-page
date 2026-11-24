// "Copy" buttons next to shell commands (e.g. docker rmi ...).
// Only copies text to the clipboard; the dashboard never runs commands.
(function () {
  "use strict";

  // Fallback for browsers without the async Clipboard API (e.g. plain http
  // on a non-localhost address, which is not a "secure context")
  function copyWithTextarea(text) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    var ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok ? Promise.resolve() : Promise.reject(new Error("copy failed"));
  }

  function copy(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    return copyWithTextarea(text);
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-copy]");
    if (!button) return;
    copy(button.dataset.copy).then(
      function () { flash(button, "Copied ✓"); },
      // Short text (fits the fixed button width); the command stays in the tooltip
      function () { flash(button, "Failed ✗"); }
    );
  });

  function flash(button, text) {
    var original = button.dataset.label || button.textContent;
    button.dataset.label = original;
    button.textContent = text;
    button.classList.add("copied");
    setTimeout(function () {
      button.textContent = original;
      button.classList.remove("copied");
    }, 1500);
  }
})();
