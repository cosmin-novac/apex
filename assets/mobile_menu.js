/* Opens and closes the menu on a phone.
 *
 * Handled here and not in a Dash callback, because Dash holds a callback back
 * while an earlier request that touches the same inputs is still running. With
 * a slow server the menu then stayed shut for as long as the request took.
 */
(function () {
    "use strict";

    document.addEventListener("click", function (e) {
        if (!e.target.closest) return;
        var open = document.body.classList;
        if (e.target.closest("#mobile-menu-btn")) {
            open.toggle("sidebar-open");
        } else if (e.target.closest("#mobile-overlay, .sidebar a")) {
            open.remove("sidebar-open");
        }
    }, true);

    // ── A swipe to the right opens the menu ──
    // It may start anywhere, not only at the left edge: Safari keeps the edge
    // for its own "back" gesture and the page never sees that finger.
    var OPEN_AFTER = 55;     // px to the right
    var start = null;

    // True where a finger moving to the right already means something else.
    function taken(el) {
        if (el.closest(".rc-slider, input[type=range], .modal, .popover, .SingleDatePicker_picker")) return true;
        if (el === document.activeElement && el.matches("input, textarea")) return true;
        for (; el && el !== document.body; el = el.parentElement) {
            // A table that was pushed to the left goes back first.
            if (el.scrollLeft > 0 && el.scrollWidth > el.clientWidth) return true;
        }
        return false;
    }

    document.addEventListener("touchstart", function (e) {
        start = null;
        if (e.touches.length !== 1 || !e.target.closest) return;
        if (!window.matchMedia("(max-width: 768px)").matches) return;
        if (document.body.classList.contains("sidebar-open")) return;
        // On a page that was zoomed in, the finger moves the page.
        if (window.visualViewport && window.visualViewport.scale > 1.05) return;
        if (taken(e.target)) return;
        start = {x: e.touches[0].clientX, y: e.touches[0].clientY};
    }, {passive: true});

    document.addEventListener("touchmove", function (e) {
        if (!start) return;
        if (e.touches.length !== 1) { start = null; return; }
        var dx = e.touches[0].clientX - start.x;
        var dy = Math.abs(e.touches[0].clientY - start.y);
        // Up, down or to the left: this finger is scrolling.
        if ((dy > 12 && dy > Math.abs(dx)) || dx < -12) { start = null; return; }
        if (dx > OPEN_AFTER && dx > 2 * dy) {
            start = null;
            document.body.classList.add("sidebar-open");
        }
    }, {passive: true});

    ["touchend", "touchcancel"].forEach(function (name) {
        document.addEventListener(name, function () { start = null; }, {passive: true});
    });
})();
