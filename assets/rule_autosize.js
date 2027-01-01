/**
 * Size the strategy card's textareas to their content.
 *
 * The expression a user opens under a condition has to be readable in full,
 * so it is a textarea with no scrollbar: this sets its height to its content
 * on every change and after Dash re-renders. The fields of the rule window are
 * sized the same way. Enter in its description writes the rule instead of
 * inserting a newline.
 */
(function () {
    "use strict";

    var SELECTOR = ".cond-code, .rule-field";

    function fit(el) {
        // A hidden page (pages stay mounted, display toggles) reports a zero
        // scrollHeight; leave it alone and let the next sweep size it.
        if (!el || !el.offsetParent) return;
        // The global .form-control rule sets height:auto !important, which an
        // ordinary inline style cannot beat.
        el.style.setProperty("height", "auto", "important");
        el.style.setProperty("height", el.scrollHeight + "px", "important");
    }

    function sweep() {
        document.querySelectorAll(SELECTOR).forEach(fit);
    }

    document.addEventListener("input", function (e) {
        if (e.target && e.target.matches && e.target.matches(SELECTOR)) fit(e.target);
    });

    // Enter writes the rule (Shift+Enter still makes a newline). The input
    // is not debounced, so Dash already holds the typed value and the
    // button can simply be clicked; leaving the field does nothing.
    document.addEventListener("keydown", function (e) {
        if (e.key !== "Enter" || e.shiftKey) return;
        var el = e.target;
        if (!el || !el.matches || !el.matches(".rule-prompt")) return;
        e.preventDefault();
        // One request at a time: the model is still writing.
        if (document.querySelector('#rule-error[data-dash-is-loading="true"]')) return;
        var btn = document.getElementById("generate-rule-button");
        if (btn) btn.click();
    });

    document.addEventListener("DOMContentLoaded", sweep);
    window.addEventListener("resize", sweep);
    if (window.MutationObserver) {
        // attributes too: navigating unhides the page by changing its style,
        // which is the moment the rows can finally be measured.
        new MutationObserver(function () {
            window.requestAnimationFrame(sweep);
        }).observe(document.documentElement, {
            childList: true, subtree: true,
            attributes: true, attributeFilter: ["style", "class"]
        });
    }
})();
