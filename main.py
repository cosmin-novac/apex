"""Apex - standalone portfolio and backtesting application."""
import json
import os
import re
import logging
import threading
from dotenv import load_dotenv

load_dotenv()

_configured_log_level = getattr(logging, (os.environ.get("APEX_LOG_LEVEL") or "INFO").upper(), logging.INFO)
_root_logger = logging.getLogger()
if not _root_logger.handlers:
    logging.basicConfig(level=_configured_log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
else:
    _root_logger.setLevel(_configured_log_level)

# Before anything can log: the server log must never carry the user's
# holdings. See core/log_privacy.py.
from core.log_privacy import install_log_privacy  # noqa: E402

install_log_privacy(_root_logger)

import dash
import dash_bootstrap_components as dbc
from dash import dcc, html, ctx, no_update, Input, Output, State
from flask import jsonify, request, send_from_directory

from pages.backtesting_sim import layout as backtesting_layout, register_callbacks as register_backtesting_callbacks
from pages.portfolio_sim import layout as portfolio_sim_layout, register_callbacks as register_portfolio_sim_callbacks
from pages.riskbands import layout as riskbands_layout, register_callbacks as register_riskbands_callbacks
from pages.portfolio_analysis import layout as portfolio_analysis_layout, register_callbacks as register_portfolio_analysis_callbacks
from pages.the_real_cost import layout as real_cost_layout, register_callbacks as register_real_cost_callbacks
from pages.buy_vs_rent import layout as buy_rent_layout, register_callbacks as register_buy_rent_callbacks
from pages.megacap_lab import layout as megacap_layout, register_callbacks as register_megacap_callbacks
from pages.landing import layout as landing_layout
from pages.legal import layout as legal_layout
from components.settings_modal import settings_button, theme_store, register_settings_callbacks
from components.rule_builder import register_rule_builder_callbacks
from components.auth import user_store, register_auth_callbacks
from components.auth_modal import auth_modal, auth_user_area, register_auth_modal_callbacks
from components.i18n import t, get_lang
from components.tr_api import (ensure_playwright_browser, note_worker_started,
                               purge_persisted_portfolios)
from core.loading import LOADING_STYLE, boot_sign, page_loading
from core.seo import register_seo_routes
from pages.stats import register_stats_routes

log = logging.getLogger(__name__)
log.info("Starting Apex application")
# Nothing of anyone's portfolio belongs on this machine; older builds
# wrote it here, so it goes on the way up.
purge_persisted_portfolios()
note_worker_started()

app = dash.Dash(
    __name__,
    title="Apex",
    external_stylesheets=[
        dbc.themes.BOOTSTRAP,
        dbc.icons.BOOTSTRAP,
    ],
    suppress_callback_exceptions=True,
    meta_tags=[{"name": "viewport", "content": "width=device-width, initial-scale=1"}],
    update_title=None,
    # The scripts are 5 MB as they are and about 1.5 MB compressed.
    compress=True,
)

# Web fonts load asynchronously (media="print" flip). As a plain stylesheet in
# external_stylesheets they are render-blocking AND block every Dash script
# below them, so a slow or blocked fonts.googleapis.com froze the whole app,
# which showed up as "the chart takes forever". Text renders in the fallback
# font immediately and swaps when the webfonts arrive.
#
# The stylesheets sit in the body, below the loading sign. In the head they keep
# the browser from drawing anything until all of them have arrived.
_FONTS_HREF = ("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700"
               "&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&display=swap")
app.index_string = f"""<!DOCTYPE html>
<html>
    <head>
        {{%metas%}}
        <title>{{%title%}}</title>
        {{%favicon%}}
        <link rel="preconnect" href="https://fonts.googleapis.com">
        <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
        <link rel="stylesheet" href="{_FONTS_HREF}" media="print" onload="this.media='all'">
        <noscript><link rel="stylesheet" href="{_FONTS_HREF}"></noscript>
        {LOADING_STYLE}
    </head>
    <body>
        {boot_sign()}
        {{%css%}}
        {{%app_entry%}}
        <footer>
            {{%config%}}
            {{%scripts%}}
            {{%renderer%}}
        </footer>
    </body>
</html>"""


sidebar = html.Div([
    dcc.Link([
        html.H2("APE\u2022X", className="sidebar-logo"),
        html.P("Portfolio & Backtesting", id="sidebar-tagline", className="sidebar-tagline"),
    ], href="/", className="sidebar-brand"),
    html.Hr(className="sidebar-divider"),
    dbc.Nav([
        dbc.NavLink([html.I(className="bi bi-bar-chart-line me-2"), html.Span("Portfolio Analysis", id="nav-text-compare")], href="/compare", id="compare-link", className="nav-link-modern"),
        dbc.NavLink([html.I(className="bi bi-wallet2 me-2"), html.Span("Investment Simulator", id="nav-text-portfolio")], href="/portfolio", id="portfolio-link", className="nav-link-modern"),
        dbc.NavLink([html.I(className="bi bi-graph-up me-2"), html.Span("Backtesting", id="nav-text-backtesting")], href="/backtesting", id="backtesting-link", className="nav-link-modern"),
        # Riskbands stays routed, but is hidden from the menu until the feature is ready.
        # dbc.NavLink([html.I(className="bi bi-shield-check me-2"), html.Span("Exit Strategy Riskbands", id="nav-text-riskbands")], href="/riskbands", id="riskbands-link", className="nav-link-modern"),
        dbc.NavLink([html.I(className="bi bi-currency-euro me-2"), html.Span("The Real Cost", id="nav-text-realcost")], href="/realcost", id="realcost-link", className="nav-link-modern"),
        dbc.NavLink([html.I(className="bi bi-house-door me-2"), html.Span("Buy or Rent", id="nav-text-buyrent")], href="/buyrent", id="buyrent-link", className="nav-link-modern"),
        dbc.NavLink([html.I(className="bi bi-trophy me-2"), html.Span("Rank Lab", id="nav-text-megacap")], href="/ranks", id="megacap-link", className="nav-link-modern"),
    ], vertical=True, pills=True, className="sidebar-nav"),
    html.Div([
        html.Div([
            settings_button,
            html.Div([
                dbc.Button(html.Span("EN", id="lang-flag-icon", style={"fontSize": "0.8rem", "fontWeight": "700"}), id="lang-dropdown-toggle", className="settings-btn", color="link", n_clicks=0),
                html.Div([
                    html.Div([html.Span("English", className="small")], id="lang-opt-en", className="lang-dropdown-item", n_clicks=0),
                    html.Div([html.Span("Deutsch", className="small")], id="lang-opt-de", className="lang-dropdown-item", n_clicks=0),
                ], id="lang-dropdown-menu", className="lang-dropdown-menu", style={"display": "none"}),
            ], className="position-relative"),
        ], className="sidebar-control-row"),
        auth_user_area(),
        html.Div([
            dcc.Link("Impressum", href="/impressum", id="sidebar-link-impressum", className="sidebar-legal-link"),
            dcc.Link("Privacy Policy", href="/privacy", id="sidebar-link-privacy", className="sidebar-legal-link"),
        ], className="sidebar-legal-links"),
    ], className="sidebar-bottom"),
], className="sidebar")

# Every page stays mounted once it has been built; navigation only toggles
# which wrapper is visible. Swapping page-content.children on every route
# change (the model before that) re-mounted the page from scratch, so every
# chart and table refetched and the page state was lost each time the user
# navigated away and back.
_PAGES = [
    # (wrapper key, layout factory, pathnames that show it)
    ("home",        landing_layout,                          ("/",)),
    ("compare",     portfolio_analysis_layout,               ("/compare",)),
    ("backtesting", backtesting_layout,                      ("/backtesting",)),
    ("psim",        portfolio_sim_layout,                    ("/portfolio",)),
    ("riskbands",   riskbands_layout,                        ("/riskbands",)),
    ("realcost",    real_cost_layout,                        ("/realcost",)),
    ("buyrent",     buy_rent_layout,                         ("/buyrent",)),
    ("ranks",       megacap_layout,                          ("/ranks", "/megacap")),
    ("impressum",   lambda lang: legal_layout("impressum", lang), ("/impressum",)),
    ("privacy",     lambda lang: legal_layout("privacy", lang),   ("/privacy",)),
]


_PAGE_KEYS = [key for key, _fn, _paths in _PAGES]


def _active_page_key(pathname):
    for key, _fn, paths in _PAGES:
        if pathname in paths:
            return key
    return "home"


# The wrappers belong to the shell, not to a callback's output: they have to
# exist before anything is mounted into them so the clientside route switch
# finds them on the very first render.
content = html.Div(
    [html.Div(page_loading(), id=f"page-wrap-{key}", style={"display": "none"}) for key in _PAGE_KEYS],
    id="page-content", className="main-content")
mobile_header = html.Div([
    html.Button(html.I(className="bi bi-list", style={"fontSize": "1.5rem"}), id="mobile-menu-btn", className="mobile-menu-btn", n_clicks=0),
    html.Span("APE\u2022X", className="mobile-header-title"),
], className="mobile-header")
mobile_overlay = html.Div(id="mobile-overlay", className="mobile-overlay", n_clicks=0)

app.layout = dbc.Container([
    dcc.Location(id="url", refresh=False),
    dcc.Store(id="page-title-sync"),
    theme_store,
    user_store,
    dcc.Store(id="lang-store", storage_type="local"),
    dcc.Store(id="portfolio-data-store", storage_type="memory"),
    # Browser-only backup of the last *real* synced portfolio. Held in memory and
    # mirrored to the per-user encrypted vault in localStorage by
    # assets/secure_store.js, keyed by the logged-in user's password-derived key,
    # so the data survives reloads but is unreadable until that user logs in.
    dcc.Store(id="local-portfolio-backup", storage_type="memory"),
    dcc.Store(id="vault-sync-dummy", storage_type="memory"),
    # Output of seed_server_copy: the browser handing its portfolio back
    # to a process that has none (pages/portfolio_analysis.py).
    dcc.Store(id="vault-seed-dummy", storage_type="memory"),
    # Outcome of the last vault read ({uid, status}), written by secure_store.js
    # AFTER it has attempted to decrypt the vault. Server callbacks that decide
    # demo-vs-real listen to this, so they never race the async decrypt.
    dcc.Store(id="vault-restore-state", storage_type="memory"),
    # Drives the vault restore permanently (clientside, no server traffic when
    # idle): the password-derived key arrives asynchronously and a login mid-
    # session must re-hydrate too, a clientside store write does not reliably
    # trigger another clientside callback, so the interval is the guaranteed
    # path. restoreBackup returns no_update on every settled tick.
    dcc.Interval(id="vault-restore-interval", interval=500),
    # Session-scoped (not local): TR credentials live in the encrypted vault and
    # are hydrated into this store only after the owner logs in, never shared
    # across profiles on the same browser.
    dcc.Store(id="tr-encrypted-creds", storage_type="memory"),
    dcc.Store(id="demo-mode", data=True, storage_type="local"),
    # Mirrors the local-auth session uid into current-user-store (components/auth.py).
    dcc.Interval(id="auth-uid-poll", interval=1000),
    auth_modal,
    dcc.Store(id="mobile-sidebar-dummy"),
    # Sink for the last-page recorder below; nothing reads it.
    dcc.Store(id="last-page-noted", storage_type="memory"),
    # Sink for the visit counter (assets/visit_counter.js); nothing reads it.
    dcc.Store(id="visit-noted", storage_type="memory"),
    # Which page wrappers have been built. See mount_pages.
    dcc.Store(id="pages-mounted", data=[]),
    # Ticks the background prefetch: one page per tick, so the work is spread
    # across round trips instead of blocking the main thread in one burst.
    dcc.Interval(id="page-prefetch", interval=700),
    dcc.Store(id="prefetch-tick"),
    mobile_header,
    mobile_overlay,
    dbc.Row([
        dbc.Col(sidebar, width=2, className="p-0 sidebar-col"),
        dbc.Col(content, width=10, className="p-0 content-col"),
    ], className="g-0"),
], fluid=True, className="app-container p-0")

app.validation_layout = html.Div([
    app.layout,
    landing_layout("en"),
    portfolio_analysis_layout("en"),
    backtesting_layout("en"),
    portfolio_sim_layout("en"),
    riskbands_layout("en"),
    real_cost_layout("en"),
    buy_rent_layout("en"),
    megacap_layout("en"),
    legal_layout("impressum", "en"),
    legal_layout("privacy", "en"),
])


# ── Come back to the page you were on ────────────────────────────────────
# A logged-in user who left the app on Backtesting starts there next time,
# not on the landing page. The path is remembered per account in this
# browser's localStorage (a route name, nothing else), and only a deliberate
# stop on the landing page overwrites it, so parking on "/" is respected.
_REMEMBERED_PAGES = '["/compare", "/portfolio", "/backtesting", "/ranks", "/realcost", "/buyrent"]'

app.clientside_callback(
    """
    function(path) {
        try {
            var uid = window.apexAuth && window.apexAuth.currentUid();
            var pages = %s;
            if (uid && (path === "/" || pages.indexOf(path) !== -1)) {
                window.localStorage.setItem("apex.lastPage." + uid, path);
            }
        } catch (e) { /* storage blocked: nothing to remember */ }
        return window.dash_clientside.no_update;
    }
    """ % _REMEMBERED_PAGES,
    Output("last-page-noted", "data"),
    Input("url", "pathname"),
)

app.clientside_callback(
    """
    function(user, path) {
        var nu = window.dash_clientside.no_update;
        try {
            // The stay-signed-in unlock is asynchronous, so the uid shows up
            // on a later poll tick than the first paint. Restore once, the
            // first time this load knows who is here; after that the URL is
            // the user's own business.
            if (window.__apexLastPageRestored) return nu;
            var uid = user && (user.uid || user.id || user);
            if (!uid) return nu;
            window.__apexLastPageRestored = true;
            if (path !== "/") return nu;
            var last = window.localStorage.getItem("apex.lastPage." + uid);
            if (last && %s.indexOf(last) !== -1) return last;
        } catch (e) { /* storage blocked: stay where we are */ }
        return nu;
    }
    """ % _REMEMBERED_PAGES,
    Output("url", "pathname", allow_duplicate=True),
    [Input("current-user-store", "data")],
    State("url", "pathname"),
    prevent_initial_call=True,
)


# In the browser, like everything else that follows a tap on a menu entry. Dash
# holds back every callback that reads the address until this one is done, so
# asking the server here made each page switch wait for its answer.
app.clientside_callback(
    """
    function(pathname) {
        const known = %s;
        if (pathname === "/megacap") return "/ranks";  // the page's earlier name
        return known.indexOf(pathname) === -1 ? "/" : window.dash_clientside.no_update;
    }
    """ % json.dumps([path for _key, _fn, paths in _PAGES for path in paths]),
    Output("url", "pathname"),
    Input("url", "pathname"),
)


# Building a page keeps a phone busy for up to a second and a half, and taps
# wait for that long. So a phone builds a page when it is opened, and only wider
# screens build the others ahead of time.
app.clientside_callback(
    """
    function(tick) {
        return window.matchMedia("(max-width: 768px)").matches
            ? window.dash_clientside.no_update : tick;
    }
    """,
    Output("prefetch-tick", "data"),
    Input("page-prefetch", "n_intervals"),
)


@app.callback([Output(f"page-wrap-{key}", "children") for key in _PAGE_KEYS]
              + [Output("pages-mounted", "data"),
                 Output("page-prefetch", "disabled")],
              [Input("url", "pathname"), Input("lang-store", "data"),
               Input("prefetch-tick", "data")],
              State("pages-mounted", "data"))
def mount_pages(pathname, lang_data, _tick, mounted):
    """Build a page the first time somebody asks for it, and never again.

    Mounting all nine up front cost about 290 kB of layout JSON and six
    thousand DOM nodes before React attached a single click handler, so the
    landing page painted while its buttons did nothing. Deferring the other
    eight to just after the first paint fixed that but only moved the cost:
    the browser then spent seven seconds on a throttled phone building pages
    nobody had asked to see, and every tap during that window felt stuck.

    So each page waits for its own first visit. The first switch to a page
    costs one round trip; after that it stays mounted, so going back is a
    style toggle and the page keeps whatever state it had. Someone who only
    ever opens two pages never pays for the other seven.

    Waiting for that first visit on its own made the first switch to a page
    cost up to 2.8 s on a throttled phone, so the rest are also prefetched in
    the background, one per tick. Each is its own round trip, which leaves the
    main thread free between them, and by the time somebody navigates the page
    is usually already there. Phones skip this, see prefetch-tick above.

    A language change rebuilds the visible page and drops the rest, which
    re-mounts them in the new language when they are next visited.
    """
    lang = get_lang(lang_data)
    active = _active_page_key(pathname)
    if ctx.triggered_id == "lang-store":
        # Everything else has to be rebuilt in the new language, so the
        # prefetch goes back to work.
        return ([fn(lang) if key == active else page_loading() for key, fn, _p in _PAGES]
                + [[active], False])

    mounted = list(mounted or [])
    if active not in mounted:
        wanted = active                       # asked for, build it now
    elif ctx.triggered_id == "prefetch-tick":
        wanted = next((k for k in _PAGE_KEYS if k not in mounted), None)
        if wanted is None:
            # Everything is up. Stop the interval rather than let it poll the
            # server every 700 ms for the rest of the session.
            return [no_update] * len(_PAGES) + [no_update, True]
    else:
        return [no_update] * len(_PAGES) + [no_update, no_update]

    mounted.append(wanted)
    done = len(mounted) == len(_PAGES)
    return ([fn(lang) if key == wanted else no_update for key, fn, _p in _PAGES]
            + [mounted, done])


app.clientside_callback(
    """
    function(pathname) {
        const routes = %s;
        let active = routes[pathname] || "home";
        return %s.map(k => k === active ? {} : {"display": "none"});
    }
    """ % (
        json.dumps({p: key for key, _fn, paths in _PAGES for p in paths}),
        json.dumps([key for key, _fn, _paths in _PAGES]),
    ),
    [Output(f"page-wrap-{key}", "style") for key in _PAGE_KEYS],
    Input("url", "pathname"),
)


app.clientside_callback(
    """
    function(pathname) {
        const page = %s[pathname];
        if (page && window.apexVisits) window.apexVisits.open(page);
        return window.dash_clientside.no_update;
    }
    """ % json.dumps({p: key for key, _fn, paths in _PAGES for p in paths}),
    Output("visit-noted", "data"),
    Input("url", "pathname"),
)


_NAV_LINKS = [("backtesting-link", "backtesting"), ("portfolio-link", "psim"), ("compare-link", "compare"),
              ("realcost-link", "realcost"), ("buyrent-link", "buyrent"), ("megacap-link", "ranks")]

app.clientside_callback(
    """
    function(pathname) {
        const page = %s[pathname];
        return %s.map(key => key === page);
    }
    """ % (
        json.dumps({p: key for key, _fn, paths in _PAGES for p in paths}),
        json.dumps([key for _link, key in _NAV_LINKS]),
    ),
    [Output(link, "active") for link, _key in _NAV_LINKS],
    Input("url", "pathname"),
)


app.clientside_callback(
    """
    function(pathname, search, current_lang) {
        var nu = window.dash_clientside.no_update;
        try {
            var lang = current_lang;
            if (lang && typeof lang === 'object' && lang.lang) lang = lang.lang;
            var params = new URLSearchParams(search || '');
            var explicitLang = params.get('lang');
            if (explicitLang === 'en' || explicitLang === 'de') return lang === explicitLang ? nu : explicitLang;
            if (lang === 'en' || lang === 'de') return nu;
            return 'en';
        } catch (err) { return nu; }
    }
    """,
    Output("lang-store", "data", allow_duplicate=True),
    [Input("url", "pathname"), Input("url", "search")],
    State("lang-store", "data"),
    prevent_initial_call="initial_duplicate",
)

app.clientside_callback(
    """
    function(n_toggle, n_en, n_de, current_lang) {
        var nu = window.dash_clientside.no_update;
        try {
            var triggered = window.dash_clientside.callback_context.triggered;
            if (!triggered || !triggered.length) return [nu, nu];
            var ids = triggered.map(function(t) { return t.prop_id.split('.')[0]; });
            if (ids.indexOf('lang-opt-en') !== -1) return [{"display": "none"}, "en"];
            if (ids.indexOf('lang-opt-de') !== -1) return [{"display": "none"}, "de"];
            if (ids.indexOf('lang-dropdown-toggle') !== -1) {
                var menu = document.getElementById('lang-dropdown-menu');
                var visible = menu && menu.style.display !== 'none';
                return [{"display": visible ? "none" : "block"}, nu];
            }
            return [nu, nu];
        } catch (err) { return [nu, nu]; }
    }
    """,
    [Output("lang-dropdown-menu", "style"), Output("lang-store", "data")],
    [Input("lang-dropdown-toggle", "n_clicks"), Input("lang-opt-en", "n_clicks"), Input("lang-opt-de", "n_clicks")],
    State("lang-store", "data"),
    prevent_initial_call=True,
)


# The loading signs carry both languages and show the one of the document.
app.clientside_callback(
    """
    function(lang) {
        if (lang && lang.lang) lang = lang.lang;
        if (lang === "de" || lang === "en") document.documentElement.lang = lang;
        return window.dash_clientside.no_update;
    }
    """,
    Output("last-page-noted", "data", allow_duplicate=True),
    Input("lang-store", "data"),
    prevent_initial_call="initial_duplicate",
)


@app.callback(Output("lang-flag-icon", "children"), Input("lang-store", "data"))
def update_lang_flag(lang_data):
    return "DE" if get_lang(lang_data) == "de" else "EN"


@app.callback(
    [Output("nav-text-compare", "children"), Output("nav-text-backtesting", "children"), Output("nav-text-portfolio", "children"), Output("nav-text-realcost", "children"), Output("nav-text-buyrent", "children"), Output("nav-text-megacap", "children"), Output("sidebar-tagline", "children"), Output("sidebar-link-impressum", "children"), Output("sidebar-link-privacy", "children")],
    Input("lang-store", "data"),
)
def update_sidebar_lang(lang_data):
    lang = get_lang(lang_data)
    return t("nav.portfolio_analysis", lang), t("nav.backtesting", lang), t("nav.investment_simulator", lang), t("nav.real_cost", lang), t("nav.buy_rent", lang), t("nav.megacap", lang), t("nav.tagline", lang), t("legal.impressum", lang), t("legal.privacy", lang)


# The menu itself is opened and closed by assets/mobile_menu.js.
app.clientside_callback(
    """
    function(pathname) {
        // A new route starts at the top, not at the previous page's
        // scroll position. Desktop scrolls .content-col, mobile the window.
        const col = document.querySelector('.content-col');
        if (col) col.scrollTop = 0;
        window.scrollTo(0, 0);
        return window.dash_clientside.no_update;
    }
    """,
    Output("mobile-sidebar-dummy", "data"),
    Input("url", "pathname"),
    prevent_initial_call=True,
)

# ── Per-user encrypted vault (assets/secure_store.js) ───────────────────
# Persist the portfolio backup + TR credentials into the logged-in user's
# encrypted localStorage vault whenever either changes, and restore them after
# login. Nothing is readable until the user logs in (no key, no decrypt).
app.clientside_callback(
    "window.dash_clientside.apexVault.persistBackup",
    Output("vault-sync-dummy", "data"),
    [Input("local-portfolio-backup", "data"), Input("tr-encrypted-creds", "data")],
    State("current-user-store", "data"),
    prevent_initial_call=True,
)
# Clearing stored data also drops the encrypted vault entry, which only the
# browser can do (the server never has the key).
app.clientside_callback(
    "window.dash_clientside.apexVault.clearVault",
    Output("vault-sync-dummy", "data", allow_duplicate=True),
    Input("clear-data-done", "data"),
    State("current-user-store", "data"),
    prevent_initial_call=True,
)
app.clientside_callback(
    "window.dash_clientside.apexVault.restoreBackup",
    [Output("local-portfolio-backup", "data", allow_duplicate=True),
     Output("tr-encrypted-creds", "data", allow_duplicate=True),
     Output("vault-restore-state", "data")],
    [Input("vault-restore-interval", "n_intervals"), Input("current-user-store", "data")],
    [State("local-portfolio-backup", "data"), State("tr-encrypted-creds", "data")],
    prevent_initial_call="initial_duplicate",
)

register_auth_callbacks(app)
register_auth_modal_callbacks(app)
register_settings_callbacks(app)
register_rule_builder_callbacks(app)
register_portfolio_analysis_callbacks(app)
register_riskbands_callbacks(app)
register_portfolio_sim_callbacks(app)
register_backtesting_callbacks(app)
register_real_cost_callbacks(app)
register_buy_rent_callbacks(app)
register_megacap_callbacks(app)

server = app.server

# ── Work that waits for the serving process ──────────────────────────────
# gunicorn runs with --preload: it imports this file in one process and then
# forks the one that answers requests. A thread that was talking to Yahoo at
# that moment stayed behind, but the lock it held was copied in the locked
# state. In the serving process nobody could ever release it, so each chart
# that needed index prices took one of the eight request threads for good, and
# after a few visits the site answered nobody. So nothing starts before the
# fork: the first request, which only the serving process sees, starts it.
_warm_up_lock = threading.Lock()
_warm_up_started = False


def _warm_up():
    try:
        from components.benchmark_data import initialize_benchmarks
        initialize_benchmarks()
    except Exception as exc:
        log.warning("Benchmark cache warm-up failed: %s", exc)
    try:
        from pages.backtesting_sim import warm_btc_prices
        warm_btc_prices()
    except Exception as exc:
        log.warning("Bitcoin price warm-up failed: %s", exc)
    # On a fresh Azure container this installs system packages, which takes
    # minutes. The Trade Republic login waits for it, the pages do not.
    try:
        ensure_playwright_browser()
    except Exception as exc:
        log.warning("Playwright browser bootstrap failed: %s", exc)


@server.before_request
def _start_warm_up():
    global _warm_up_started
    if _warm_up_started:
        return
    with _warm_up_lock:
        if _warm_up_started:
            return
        _warm_up_started = True
    threading.Thread(target=_warm_up, name="warm-up", daemon=True).start()


@server.after_request
def _cache_versioned_assets(response):
    """Let the browser keep files whose address changes with their content.

    Dash adds ?m=<time of change> to scripts and styles. Without this the
    browser asks about each of them again on every visit, and the page waits.
    """
    if (response.status_code in (200, 304) and request.args.get("m")
            and request.path.startswith("/assets/")):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


@server.route("/favicon.ico")
@server.route("/_favicon.ico")
def _serve_favicon():
    return send_from_directory(os.path.dirname(__file__), "ape.ico", mimetype="image/x-icon")


@server.route("/api/sync-state")
def _sync_state():
    """Whether this user's background sync is running or has landed.

    A plain HTTP endpoint on purpose. Everything else the syncing modal knows
    arrives through a Dash callback, and on a phone that channel can stop:
    when the screen locks or the user switches apps the tab is suspended, and
    a request that was in flight then never settles, so the renderer holds
    back every later callback that touches the same stores. The poll keeps
    ticking, nothing is sent, and the modal sits on its last progress line.
    assets/sync_watchdog.js reads this with a bare fetch, which nothing in
    the renderer can hold back, and reloads the page if a finished sync is
    not being delivered (see the file for why a reload is the right hammer).

    Returns no portfolio data: only timings, and whether a sync is under way.
    """
    uid = (request.args.get("uid") or "").strip()
    # The id names a directory under the cache root, so nothing but the
    # characters an account id is made of gets through.
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", uid or ""):
        return jsonify({"error": "invalid uid"}), 400
    from components.tr_api import sync_state
    resp = jsonify(sync_state(uid))
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _deployed_commit() -> str:
    """The commit the deploy wrote into the package, empty when run locally."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "deployed_commit.txt"), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


# Read once at start: the next deploy replaces the file while this process
# still runs the old code.
DEPLOYED_COMMIT = _deployed_commit()


@server.route("/api/version")
def _version():
    """Which commit answers. The deploy waits here until the new one does."""
    resp = jsonify({"commit": DEPLOYED_COMMIT})
    resp.headers["Cache-Control"] = "no-store"
    return resp


# robots.txt, sitemap.xml and llms.txt are generated from core/seo.py with the
# canonical domain injected from APEX_CANONICAL_DOMAIN (no hardcoded host).
register_seo_routes(server)
# POST /api/visit counts, GET /stats shows the numbers to the operator.
register_stats_routes(server)


if __name__ == "__main__":
    debug = os.environ.get("DASH_DEBUG", "1") == "1"
    port = int(os.environ.get("PORT", 8888))
    use_reloader_default = debug and os.name != "nt"
    use_reloader = os.environ.get("DASH_USE_RELOADER", "1" if use_reloader_default else "0") == "1"
    # threaded=True so the dev server can answer the TR sync-progress poll while a
    # blocking portfolio sync is in flight (otherwise the single request thread is
    # occupied by the sync and the progress bar never updates until it finishes).
    app.run_server(debug=debug, port=port, use_reloader=use_reloader, threaded=True)
