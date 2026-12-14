// "Top" button: shown only after scrolling down a long page, scrolls back up.
// Without JavaScript the link stays hidden; nothing else depends on it.
(function () {
  "use strict";

  var button = document.getElementById("to-top");
  if (!button) {
    return;
  }

  function update() {
    button.hidden = window.scrollY < 400;
  }

  button.addEventListener("click", function (event) {
    event.preventDefault();
    var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, behavior: reduce ? "auto" : "smooth" });
  });

  window.addEventListener("scroll", update, { passive: true });
  update();
})();
