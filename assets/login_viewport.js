/**
 * Keeps the page at its normal size while a login window is open on a phone.
 *
 * Tapping a small field elsewhere in the app makes an iPhone zoom in, and the
 * zoom stays. A login window opened after that would be cut off, and since
 * pinching is off inside it (style.css), nobody could zoom back out. Setting
 * maximum-scale resets the zoom. The old value returns when the window
 * closes, so charts and tables can still be zoomed.
 */
(function () {
  "use strict";

  var original = null;

  function update() {
    var meta = document.querySelector('meta[name="viewport"]');
    if (!meta) return;
    var open = !!document.querySelector(".modal-dialog.auth-modal, .modal-dialog.tr-modal");
    if (open && original === null) {
      original = meta.getAttribute("content");
      meta.setAttribute("content", original + ", maximum-scale=1");
    } else if (!open && original !== null) {
      meta.setAttribute("content", original);
      original = null;
    }
  }

  // The windows are added as direct children of body when they open.
  new MutationObserver(update).observe(document.body, { childList: true });
})();
