// Container logs and inspect pages.
// Logs: loaded only when the user picks a size. Inspect (data-kind="inspect"):
// loaded right away, and again with the Reload button. The collector hides
// secret-looking environment values; "Show values" (only offered when the
// collector allows it) loads them again unmasked.
// POST creates a request for the collector (via the shared trigger directory),
// then GET /logs/<request id> is polled until the text is ready.
(function () {
  "use strict";

  var POLL_MS = 500;       // how often to ask whether the logs are ready
  var TIMEOUT_MS = 60000;  // give up if the collector does not answer

  var root = document.getElementById("logs");
  if (!root) return;

  var isInspect = root.dataset.kind === "inspect";
  var containerId = root.dataset.containerId;
  var requestUrl = root.dataset.requestUrl;  // inspect pages: where to POST the request
  var containerName = root.dataset.containerName;
  var output = document.getElementById("logs-output");
  var statusText = document.getElementById("logs-status");
  var download = document.getElementById("logs-download");
  var wrap = document.getElementById("logs-wrap");
  // Logs: one button per size; inspect: only the Reload button
  var buttons = root.querySelectorAll("button[data-lines], #logs-reload");
  var revealButton = document.getElementById("inspect-reveal");
  var maskedNote = document.getElementById("inspect-masked");
  var currentText = "";
  var revealed = false;  // inspect: is the text on the page unmasked?

  function setStatus(text) { statusText.textContent = text; }

  function setBusy(busy) {
    buttons.forEach(function (b) { b.disabled = busy; });
    if (revealButton) revealButton.disabled = busy;
  }

  // Inspect: explain hidden values and offer "Show values" / "Hide values"
  function showMasking(result) {
    if (!maskedNote || !revealButton) return;
    revealed = result.revealed;
    if (result.revealed) {
      maskedNote.textContent = "Secret-looking environment values are shown unmasked.";
    } else if (result.masked > 0) {
      maskedNote.textContent = result.masked + (result.masked === 1 ? " environment value looks" : " environment values look") +
        " secret and " + (result.masked === 1 ? "is" : "are") + " hidden as ***." +
        (result.revealAllowed ? "" : " Showing them is turned off (COLLECTOR_INSPECT_SHOW_SECRETS on the collector).");
    }
    maskedNote.hidden = !(result.revealed || result.masked > 0);
    revealButton.hidden = !(result.revealAllowed && (result.revealed || result.masked > 0));
    revealButton.textContent = result.revealed ? "Hide values" : "Show values";
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function formatSize(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / 1024 / 1024).toFixed(1) + " MB";
  }

  async function waitForResult(requestId) {
    var started = Date.now();
    while (Date.now() - started < TIMEOUT_MS) {
      await sleep(POLL_MS);
      var response = await fetch("/logs/" + requestId, { cache: "no-store" });
      if (response.status === 202) continue;  // still pending
      if (response.ok) {
        return {
          text: await response.text(),
          truncated: response.headers.get("X-Logs-Truncated") === "1",
          masked: parseInt(response.headers.get("X-Inspect-Masked") || "0", 10) || 0,
          revealed: response.headers.get("X-Inspect-Revealed") === "1",
          revealAllowed: response.headers.get("X-Inspect-Reveal-Allowed") === "1"
        };
      }
      var data = await response.json().catch(function () { return {}; });
      throw new Error(data.error || "HTTP " + response.status);
    }
    throw new Error("The collector did not respond. Is it running?");
  }

  // lines: logs size; reveal: inspect only, ask for unmasked values
  async function load(lines, reveal) {
    setBusy(true);
    if (!isInspect) {
      buttons.forEach(function (b) { b.classList.toggle("active", b.dataset.lines === lines); });
    }
    setStatus("Loading…");
    var url = isInspect ? requestUrl + (reveal ? "?reveal=true" : "")
            : "/containers/" + encodeURIComponent(containerId) + "/logs?lines=" + encodeURIComponent(lines);
    try {
      var response = await fetch(url, { method: "POST", headers: { "X-Requested-By": "dashboard" } });
      var data = await response.json().catch(function () { return {}; });
      if (!response.ok) throw new Error(data.detail || "HTTP " + response.status);

      var result = await waitForResult(data.request_id);
      currentText = result.text;
      // textContent never interprets the logs as HTML
      output.textContent = currentText || "(no output)";
      output.hidden = false;
      download.disabled = currentText === "";
      if (isInspect) {
        showMasking(result);
        output.scrollTop = 0;
        setStatus(formatSize(new Blob([currentText]).size) + " · loaded " + new Date().toLocaleTimeString());
        return;
      }
      output.scrollTop = output.scrollHeight;   // newest lines at the bottom
      var count = currentText === "" ? 0 : currentText.split("\n").length - 1;
      setStatus(count + " lines · " + formatSize(new Blob([currentText]).size) +
                (result.truncated ? " · truncated: only the newest part is shown" : "") +
                " · loaded " + new Date().toLocaleTimeString());
      // Keep the choice in the URL, so the tab can be reloaded or bookmarked
      history.replaceState(null, "", "?lines=" + encodeURIComponent(lines));
    } catch (err) {
      setStatus("Could not load " + (isInspect ? "inspect data" : "logs") + ": " + err.message);
    } finally {
      setBusy(false);
    }
  }

  // load() handles its own errors, so nothing waits for it: `void` marks that on purpose
  buttons.forEach(function (b) {
    // Reload keeps the current inspect mode (masked or not)
    b.addEventListener("click", function () { void load(b.dataset.lines, revealed); });
  });

  if (revealButton) {
    revealButton.addEventListener("click", function () { void load(undefined, !revealed); });
  }

  wrap.addEventListener("change", function () {
    output.classList.toggle("wrap-lines", wrap.checked);
  });

  // Saved from the text already in the browser, no second request
  download.addEventListener("click", function () {
    var blob = new Blob([currentText], { type: isInspect ? "application/json" : "text/plain" });
    var link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = containerName + (isInspect ? "-inspect-" : "-logs-") +
                    new Date().toISOString().replace(/[:.]/g, "-") + (isInspect ? ".json" : ".txt");
    link.click();
    URL.revokeObjectURL(link.href);
  });

  if (isInspect) void load();
  else if (root.dataset.initialLines) void load(root.dataset.initialLines);
})();
