"""What the user sees while Apex is still loading.

Two moments used to be a blank page. Before the scripts arrive the browser has
nothing to draw, and a page that is opened for the first time stays empty until
the server has sent it. Both show the same spinner and sentence now.

The styles are inline in the document head because the spinner has to be there
before any stylesheet or script has been downloaded.
"""

from dash import html

from components.i18n import t

LOADING_STYLE = """<style>
.apex-boot, .page-loading {
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: 16px; color: #64748b;
    font: 500 1rem Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif;
}
.apex-boot { position: fixed; inset: 0; z-index: 2000; background: #f8fafc; }
.page-loading { min-height: 70vh; }
.apex-boot.night { background: #0f172a; }
.apex-boot.night, .theme-night .page-loading { color: #94a3b8; }
.apex-spinner {
    width: 40px; height: 40px; border-radius: 50%;
    border: 4px solid rgba(99, 102, 241, .2); border-top-color: #6366f1;
    animation: apex-spin .9s linear infinite;
}
@keyframes apex-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .apex-spinner { animation-duration: 3s; } }
html[lang="de"] .loading-en, html:not([lang="de"]) .loading-de { display: none; }
</style>"""

# The sign leaves as soon as the app has drawn its frame. From there on the
# sign inside the page wrapper takes over. The language and the theme are read
# from where the two dcc.Store components keep them.
_BOOT_SCRIPT = """<script>
(function () {
    var boot = document.getElementById("apex-boot");
    function stored(key) {
        try { return JSON.parse(window.localStorage.getItem(key)); } catch (e) { return null; }
    }
    var lang = new URLSearchParams(window.location.search).get("lang");
    if (lang !== "de" && lang !== "en") {
        lang = stored("lang-store");
        if (lang && lang.lang) lang = lang.lang;
    }
    document.documentElement.lang = lang === "de" ? "de" : "en";
    if (stored("theme-store") === "night") {
        boot.classList.add("night");
        // The app sets this class too, but only once its scripts have run.
        // Until then the page behind the sign would be drawn in white.
        document.body.classList.add("theme-night");
    }
    var watcher = new MutationObserver(function () {
        if (!document.getElementById("page-content")) return;
        watcher.disconnect();
        boot.remove();
    });
    watcher.observe(document.body, { childList: true, subtree: true });
})();
</script>"""


def boot_sign() -> str:
    """HTML for the top of the body, ahead of every stylesheet and script."""
    return (
        '<div id="apex-boot" class="apex-boot" role="status">'
        '<div class="apex-spinner"></div><div>'
        f'<span class="loading-de">{t("app.loading", "de")}</span>'
        f'<span class="loading-en">{t("app.loading", "en")}</span>'
        '</div></div>' + _BOOT_SCRIPT
    )


def page_loading():
    """Stands in a page wrapper until the page itself is there.

    Carries both languages, because the wrappers are part of the layout, which
    the server builds before it knows the visitor's language.
    """
    return html.Div([
        html.Div(className="apex-spinner"),
        html.Div([
            html.Span(t("app.page_loading", "de"), className="loading-de"),
            html.Span(t("app.page_loading", "en"), className="loading-en"),
        ]),
    ], className="page-loading", role="status")
