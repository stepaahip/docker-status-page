// Settings page: sends changed values (or a reset) to the dashboard, which passes them
// to the collector as a request file; waits for the collector's answer, then reloads.
(function () {
  "use strict";

  var POLL_MS = 500;       // how often to ask whether the collector has answered
  var TIMEOUT_MS = 30000;  // give up if the collector does not answer

  var root = document.getElementById("settings");
  var saveButton = document.getElementById("settings-save");
  var resetAllButton = document.getElementById("settings-reset-all");
  var message = document.getElementById("settings-message");
  if (!root || !saveButton) return;

  function showMessage(text, isError) {
    message.textContent = text;
    message.classList.toggle("settings-error", Boolean(isError));
  }

  function setBusy(busy) {
    root.querySelectorAll("button").forEach(function (button) { button.disabled = busy; });
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  // Only the fields whose value differs from the one shown when the page loaded
  function changedValues() {
    var changes = {};
    root.querySelectorAll("[data-key]").forEach(function (input) {
      if (!input.disabled && input.value.trim() !== input.dataset.initial) {
        changes[input.dataset.key] = input.value.trim();
      }
    });
    return changes;
  }

  async function waitForResult(requestId) {
    var started = Date.now();
    while (Date.now() - started < TIMEOUT_MS) {
      await sleep(POLL_MS);
      var response;
      try {
        response = await fetch("/settings/requests/" + requestId, { cache: "no-store" });
      } catch (err) {
        continue;  // temporary network error: keep polling until the timeout
      }
      if (response.status === 202) continue;  // the collector has not answered yet
      var data = await response.json().catch(function () { return {}; });
      if (data.state === "ok") {
        window.location.reload();
        return;
      }
      throw new Error(data.message || data.detail || "The change was not saved.");
    }
    throw new Error("The collector did not respond. Is it running?");
  }

  async function send(changes) {
    setBusy(true);
    showMessage("Saving…", false);
    try {
      var response = await fetch("/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Requested-By": "dashboard" },
        body: JSON.stringify({ changes: changes }),
      });
      var data = await response.json().catch(function () { return {}; });
      if (!response.ok) throw new Error(data.detail || "HTTP " + response.status);
      await waitForResult(data.request_id);
    } catch (err) {
      setBusy(false);
      showMessage(err.message, true);
    }
  }

  saveButton.addEventListener("click", function () {
    var changes = changedValues();
    if (Object.keys(changes).length === 0) {
      showMessage("Nothing changed.", false);
      return;
    }
    void send(changes);
  });

  // "Reset to .env" next to a setting: one click, nothing else changes
  root.addEventListener("click", function (event) {
    var button = event.target.closest("[data-reset]");
    if (!button) return;
    var changes = {};
    changes[button.dataset.reset] = null;
    void send(changes);
  });

  if (resetAllButton) {
    resetAllButton.addEventListener("click", function () {
      var changes = {};
      resetAllButton.dataset.keys.split(",").forEach(function (key) { changes[key] = null; });
      void send(changes);
    });
  }
})();
