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
})();
