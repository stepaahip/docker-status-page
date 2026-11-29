// Manual refresh button: asks the collector for a pass, keeps the button
// disabled until the pass is done, then reloads the page with fresh data.
(function () {
  "use strict";

  var POLL_MS = 1000;      // how often to ask whether the pass is done
  var TIMEOUT_MS = 60000;  // give up if the collector does not answer

  var button = document.getElementById("refresh-button");
  var message = document.getElementById("refresh-message");
  if (!button) return;

  function setBusy(busy) {
    button.disabled = busy;
    button.textContent = busy ? "Collecting…" : "Refresh";
  }

  function showMessage(text) {
    if (message) message.textContent = text;
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  async function waitUntilDone() {
    var started = Date.now();
    while (Date.now() - started < TIMEOUT_MS) {
      await sleep(POLL_MS);
      try {
        var response = await fetch("/refresh/status", { cache: "no-store" });
        var data = await response.json();
        if (!data.pending) {
          window.location.reload();
          return;
        }
      } catch (err) {
        // Temporary network error: keep polling until the timeout
      }
    }
    setBusy(false);
    showMessage("The collector did not respond. Is it running?");
  }

  button.addEventListener("click", async function () {
    setBusy(true);
    showMessage("");
    try {
      var response = await fetch("/refresh", {
        method: "POST",
        headers: { "X-Requested-By": "dashboard" },
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
    } catch (err) {
      setBusy(false);
      showMessage("Could not request a refresh.");
      return;
    }
    // waitUntilDone() handles its own errors: `void` marks that nothing waits for it
    void waitUntilDone();
  });

  // Someone already requested a refresh (e.g. in another tab): wait for it too
  if (button.dataset.pending === "true") {
    setBusy(true);
    void waitUntilDone();
  }
})();
