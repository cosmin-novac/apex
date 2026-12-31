/* Makes the charts fit a phone.
 *
 * Dragging a chart on a touch screen should scroll the page. Plotly's default
 * dragmode is "zoom", so a swipe that starts over a chart drew a zoom box and
 * left the reader in a range they never asked for, with no modebar to undo it
 * (displayModeBar is off everywhere in this app).
 *
 * The server draws every chart for a desktop. Below the phone breakpoint the
 * parts that cost a narrow chart its width or cover its lines are changed
 * here, and changed back if the window grows past it: the title beside the y
 * axis (its unit is on every tick), a legend that lies on the lines, and the
 * row height of the Rank Lab timeline.
 *
 * The portfolio chart is handled in its own clientside callback instead, keyed
 * off the narrow-screen store. It arrives here with dragmode false and is left
 * as it is.
 */
(function () {
    "use strict";

    var MQ = "(max-width: 768px)";
    var ADOPTED = "__apexAdopted";
    var DESKTOP = "__apexDesktopLayout";

    function narrow() {
        return window.matchMedia(MQ).matches;
    }

    // The value at a path such as "yaxis.title.text". Plotly also takes a
    // title as a plain string.
    function read(layout, path) {
        var parts = path.split("."), node = layout;
        for (var i = 0; i < parts.length; i++) {
            if (node === null || node === undefined) return undefined;
            if (typeof node === "string") return parts[i] === "text" ? node : undefined;
            node = node[parts[i]];
        }
        return node;
    }

    function phoneLayout(gd) {
        var lay = gd.layout || {}, full = gd._fullLayout, out = {dragmode: false};
        // null and not "": Plotly keeps the room for an empty title.
        ["yaxis", "yaxis2"].forEach(function (axis) {
            if (read(lay, axis + ".title.text")) out[axis + ".title.text"] = null;
        });
        if (full.xaxis && full.xaxis.type === "date" && read(lay, "xaxis.title.text")) {
            out["xaxis.title.text"] = null;
        }
        if (full.showlegend && lay.legend) {
            out["legend.font.size"] = 10;
            out["legend.x"] = 0;
            out["legend.xanchor"] = "left";
            if (lay.legend.y > 0 && lay.legend.y <= 1) {
                out["legend.y"] = -0.08;
                out["legend.yanchor"] = "top";
                out["legend.borderwidth"] = 0;
            }
        }
        var map = (gd.data || [])[0];
        if (map && map.type === "heatmap" && map.y) {
            out.height = 11 * map.y.length + 60;
            out["yaxis.tickfont.size"] = 8;
        }
        return out;
    }

    // Two names per row over the full width of the chart. The legend is placed
    // relative to the plot, so this waits until the plot has its final size.
    function widenLegend(gd) {
        var full = gd._fullLayout, size = full && full._size;
        if (!size || !gd[DESKTOP] || !full.showlegend || !(gd.layout || {}).legend) return;
        // Plotly adds the line sample and a gap to each name.
        var name = Math.floor((full.width - 12) / 2) - 45;
        // The names need about 95 px. With less, each gets a row of its own.
        if (name < 95) name = null;
        gd[DESKTOP]["legend.entrywidth"] = null;
        window.Plotly.relayout(gd, {
            "legend.x": (4 - size.l) / size.w,
            "legend.entrywidth": name,
            "legend.font.size": name && name < 115 ? 9 : 10,
        });
    }

    function setScale(gd, shown) {
        var map = (gd.data || [])[0];
        if (map && map.type === "heatmap") map.showscale = shown;
    }

    function fit(gd) {
        if (!window.Plotly || !gd || !gd._fullLayout) return;
        var phone = narrow();
        // Relayout only on a real change: this runs from plotly_afterplot,
        // and a relayout fires plotly_afterplot again.
        if (gd._fullLayout.dragmode === (phone ? false : "zoom")) return;
        var change;
        if (phone) {
            change = phoneLayout(gd);
            gd[DESKTOP] = {};
            Object.keys(change).forEach(function (path) {
                var value = read(gd.layout, path);
                gd[DESKTOP][path] = value === undefined ? null : value;
            });
        } else {
            change = Object.assign({}, gd[DESKTOP], {dragmode: "zoom"});
            gd[DESKTOP] = null;
        }
        setScale(gd, !phone);
        var done = window.Plotly.relayout(gd, change);
        if (phone && done && done.then) done.then(function () { widenLegend(gd); });
    }

    function adopt(gd) {
        if (!gd[ADOPTED]) {
            gd[ADOPTED] = true;
            if (typeof gd.on === "function") {
                gd.on("plotly_afterplot", function () { fit(gd); });
            }
        }
        fit(gd);
    }

    function sweep() {
        var plots = document.querySelectorAll(".js-plotly-plot");
        for (var i = 0; i < plots.length; i++) adopt(plots[i]);
    }

    if (document.readyState !== "loading") sweep();
    document.addEventListener("DOMContentLoaded", sweep);
    window.addEventListener("resize", sweep);

    // Dash mounts graphs long after load and swaps them on navigation, so the
    // sweep follows the DOM rather than a single ready event.
    if (window.MutationObserver) {
        new MutationObserver(sweep)
            .observe(document.documentElement, {childList: true, subtree: true});
    }
})();
