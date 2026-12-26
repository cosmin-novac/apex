/**
 * visit_counter.js
 *
 * Tells the server which page was opened, and the first time somebody operates
 * something on it. Sends a page key and nothing else, and stores nothing in the
 * visitor's browser. See core/visit_stats.py for what is kept.
 *
 * "apex.skipVisits" is only set by the /stats page, so the operator's own
 * browser stays out of the numbers.
 */
(function () {
  "use strict";

  var sent = {};

  function report(page, event) {
    var key = page + " " + event;
    if (sent[key] || navigator.webdriver) return;
    try {
      if (window.localStorage.getItem("apex.skipVisits")) return;
    } catch (e) { /* storage blocked: a visitor like any other */ }
    sent[key] = true;
    fetch("/api/visit", {
      method: "POST",
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page: page, event: event })
    }).catch(function () { /* a lost count is not worth an error */ });
  }

  function onUse(e) {
    if (!e.isTrusted || !e.target.closest) return;
    if (e.type === "pointerdown" &&
        !e.target.closest("button, input, select, textarea, label, .btn, .Select, .rc-slider")) return;
    var wrap = e.target.closest("[id^='page-wrap-']");
    if (wrap) report(wrap.id.slice("page-wrap-".length), "use");
  }

  document.addEventListener("pointerdown", onUse, true);
  document.addEventListener("input", onUse, true);

  window.apexVisits = { open: function (page) { report(page, "open"); } };
})();
