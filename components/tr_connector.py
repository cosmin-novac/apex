"""
Trade Republic Connector Component
Real authentication using pytr library
"""

import dash
from dash import html, dcc, Input, Output, State, callback, no_update, ctx, ClientsideFunction
import dash_bootstrap_components as dbc
from dash.exceptions import PreventUpdate
import json
import time
from datetime import datetime

# Import the TR API wrapper
from components.tr_api import (
    initiate_login,
    complete_login,
    awaiting_code,
    cancel_login,
    prepare_login,
    fetch_portfolio,
    fetch_all_data,
    reconnect,
    disconnect,
    drop_connection,
    is_connected,
    has_session,
    friendly_tr_error,
    decrypt_credentials,
)
from components import auth
from components.i18n import t, get_lang, tr_message
from core import utils as cu


def _tr_error_alert(message, lang, color="warning"):
    text = tr_message(message or "Trade Republic sync failed. Please try again.", lang)
    return dbc.Alert(text, color=color, className="tr-feedback mb-0 small")


def _verify_btn_label(lang):
    return t("tr.verify", lang)


# Texts the clientside callbacks write, in both languages.
_JS_TEXT = json.dumps({
    lang: {key: t(f"tr.{key}", lang)
           for key in ("sending", "verifying", "send_code",
                       "st_syncing", "st_refreshing", "st_reconnecting")}
    for lang in ("en", "de")
})
_JS_PICK = ("var T = " + _JS_TEXT + "[(lang && lang.lang ? lang.lang : lang) === 'en' ? 'en' : 'de'];")


def _refreshed_reconnect_token(uid):
    """The browser's reconnect token, rebuilt around the current session jar.

    Nothing of the session lasts on this machine: the jar sits on RAM-backed
    storage for the length of a flow and is handed back to the browser, which
    is the only place it survives.
    """
    try:
        from components.tr_api import get_connection
        conn = get_connection(uid)
        if not conn.phone_no:
            return no_update
        return conn.get_encrypted_credentials(conn.phone_no)
    except Exception:
        return no_update


def _start_background_sync(uid, flow):
    """Kick off the portfolio sync without blocking this HTTP request.

    The sync can run for many minutes; holding the callback request open for
    it meant Azure's ~230 s gateway limit killed the response with a 504 and
    the UI hung in the syncing view forever. The delivery callback below
    picks the outcome up from the 1 s progress poll instead.
    """
    from components.tr_api import start_fetch_async
    start_fetch_async(user_id=uid, flow=flow)


# ── What the syncing UI does on each poll tick ───────────────────────────
# A sync is only declared dead after this long with no progress written and
# no portfolio cached. Wall clock read off files, not a per worker tick
# count: gunicorn runs several workers, the poll alternates between them, so
# each worker saw only a fraction of the ticks and the real deadline was
# whatever the split happened to be.
_SYNC_SILENCE_SECONDS = 180


def resolve_sync_outcome(uid, silence_seconds=_SYNC_SILENCE_SECONDS):
    """Decide whether a background sync has landed, and how it went.

    Returns a result marker (``{"success": ..., "error": ..., "flow": ...}``)
    once the sync is over, or None meaning "still running, keep waiting".

    Every signal here lives on disk, because the poll that reads it can land
    on a different gunicorn worker than the one running the sync.
    """
    from components.tr_api import (consume_fetch_result, fresh_portfolio_since,
                                   get_fetch_progress, has_portfolio_in_memory,
                                   peek_fetch_result, sync_started_ts)

    started = sync_started_ts(uid)
    # Look before taking. The portfolio is held in the memory of whichever
    # worker ran the sync, and nowhere else: a worker that took the marker
    # without having the data would consume the one signal the right worker
    # is waiting for and report a finished sync as a failure. Leaving it
    # alone costs a poll tick, and the poll alternates between workers.
    pending = peek_fetch_result(uid)
    if pending and pending.get("success") and not has_portfolio_in_memory(uid):
        return None
    marker = consume_fetch_result(uid)
    if marker is not None:
        return marker

    if get_fetch_progress(uid):
        # Still working. Progress outranks anything else on disk: the
        # portfolio cache is rewritten at the end of a run, but an older one
        # from a previous sync may be sitting there, and calling that a
        # result would cut this run short in the UI.
        return None

    # No marker and no live progress. The marker is a convenience, not the
    # truth: it is a single file, read once and then deleted, so a second
    # worker's poll, a restarted sync or a crash between the portfolio being
    # ready and the marker being written all lose it. What a finished sync
    # really leaves behind is the portfolio itself, so that decides the
    # outcome: a sync that landed is never reported as a failure.
    if fresh_portfolio_since(uid, started):
        return {"success": True, "flow": "recovered"}

    if started and (time.time() - started) < silence_seconds:
        # Started, but nothing written yet: login, the WAF challenge, or the
        # gap between clearing progress and writing the marker. Give it time.
        return None

    return {"success": False,
            "error": "The sync stopped without finishing. Please try again."}


def code_step(uid, step, lang):
    """What the window shows when a code is out but the form is still there.

    The code field used to come only with the answer to "request code". On a
    phone people open the Trade Republic app for the code while that request
    runs; the phone then drops the answer, or reloads the page, and the field
    never appeared. The server knows that a code is out, so it is asked.

    Returns None when there is nothing to change, else the values for the four
    views, the step, both feedback lines, the status class and its text.
    """
    if step != "initial" or not uid or not awaiting_code(uid):
        return None
    return ({"display": "none"}, {"display": "block"}, {"display": "none"}, {"display": "none"},
            "otp", "", "", "connection-status connecting", t("tr.st_code", lang))


def create_tr_connector_card(lang="de"):
    """Create the Trade Republic connection content for modal."""
    return html.Div([
        html.Div(id="tr-connection-status", className="connection-status disconnected", children=[
            html.I(className="bi bi-circle-fill status-dot me-2"),
            html.Span(t("tr.not_connected", lang), id="tr-status-text")
        ]),

        # All views in one container
        html.Div([
            # === INITIAL VIEW (Login form) ===
            html.Div([
                html.P(t("tr.secure_desc", lang), className="tr-intro"),

                # Saved-credentials guidance. Both variants stay in the DOM
                # permanently (only styles toggle): removing tr-reconnect-link
                # from the layout breaks every callback that has it as an
                # Input with a renderer ReferenceError.
                html.Div(id="tr-saved-creds-section", children=[
                    dbc.Alert([
                        html.I(className="bi bi-key me-2"),
                        html.Span(id="tr-saved-session-text"),
                        html.A(id="tr-reconnect-link", href="#", className="alert-link"),
                    ], id="tr-reconnect-ready-alert", color="success", className="mb-3 small",
                       style={"display": "none"}),
                    dbc.Alert([
                        html.I(className="bi bi-arrow-clockwise me-2"),
                        html.Span(id="tr-reauth-hint-text"),
                    ], id="tr-reconnect-expired-alert", color="info", className="mb-3 small",
                       style={"display": "none"}),
                ], style={"display": "none"}),

                html.Label(t("tr.phone", lang), htmlFor="tr-phone-input", className="auth-label"),
                dbc.Input(
                    id="tr-phone-input",
                    type="tel",
                    placeholder=t("tr.phone_ph", lang),
                    autoComplete="tel",
                    className="auth-input mb-3",
                ),

                html.Label(t("tr.pin", lang), htmlFor="tr-pin-input", className="auth-label"),
                dbc.Input(
                    id="tr-pin-input",
                    type="password",
                    placeholder=t("tr.pin_ph", lang),
                    maxLength=4,
                    inputMode="numeric",
                    autoComplete="off",
                    className="auth-input mb-3",
                ),

                dbc.Button(t("tr.send_code", lang), id="tr-start-auth-btn", color="primary",
                           className="auth-submit w-100", n_clicks=0),

                # Live status while the code request is in flight (the WAF
                # browser dance can take a while), fed by the progress poll.
                html.Div(id="tr-initiate-status", className="text-center text-muted small mt-2"),
                html.Div(id="tr-auth-feedback", className="mt-2", role="alert"),
            ], id="tr-initial-view"),

            # === OTP VIEW (Verification code entry) ===
            html.Div([
                html.P(t("tr.otp_instruction", lang), className="tr-intro"),

                html.Label(t("tr.code", lang), htmlFor="tr-otp-input", className="auth-label"),
                dbc.Input(
                    id="tr-otp-input",
                    type="text",
                    placeholder="0000",
                    maxLength=4,
                    inputMode="numeric",
                    autoComplete="one-time-code",
                    className="auth-input tr-otp mb-3",
                ),

                dbc.Button(_verify_btn_label(lang), id="tr-verify-otp-btn", color="primary",
                           className="auth-submit w-100", n_clicks=0),

                dbc.Button([
                    html.I(className="bi bi-arrow-left me-1"),
                    t("tr.back", lang),
                ], id="tr-back-btn", color="link", className="auth-link w-100 mt-2", n_clicks=0),

                html.Div(id="tr-otp-feedback", className="mt-2", role="alert"),
            ], id="tr-otp-view", style={"display": "none"}),

            # === SYNCING VIEW (Data fetch in progress) ===
            html.Div([
                html.H5(t("tr.syncing", lang), className="tr-sync-title"),
                html.P(t("tr.syncing_desc", lang), className="tr-intro"),

                # Live progress, polled from the server while the fetch runs.
                dbc.Progress(
                    id="tr-sync-progress-bar",
                    value=0, label="", striped=True, animated=True,
                    className="mb-2", style={"height": "20px"},
                ),
                html.Div(t("tr.starting", lang), id="tr-sync-current-step",
                         className="small fw-medium mb-1"),
                html.Div("", id="tr-sync-elapsed", className="text-muted small mb-0"),

                html.P(t("tr.large_portfolio", lang), className="text-muted small mt-3 mb-0"),

                # Polls fetch progress; enabled on sync start, disabled when done.
                dcc.Interval(id="tr-sync-progress-interval", interval=800, disabled=True),
            ], id="tr-syncing-view", style={"display": "none"}),

            # === CONNECTED VIEW ===
            html.Div([
                html.Div(id="tr-portfolio-summary", className="mb-3"),

                dbc.Row([
                    dbc.Col([
                        dbc.Button([
                            html.I(className="bi bi-arrow-repeat me-1"),
                            t("tr.refresh", lang),
                        ], id="tr-refresh-btn", color="primary", outline=True, className="w-100", size="sm", n_clicks=0),
                    ], width=6),
                    dbc.Col([
                        dbc.Button([
                            html.I(className="bi bi-box-arrow-right me-1"),
                            t("tr.disconnect", lang),
                        ], id="tr-disconnect-btn", color="danger", outline=True, className="w-100", size="sm", n_clicks=0),
                    ], width=6),
                ]),

                html.Div(id="tr-connected-feedback", className="small mt-2 text-center"),
            ], id="tr-connected-view", style={"display": "none"}),
        ], id="tr-auth-content"),

        # Hidden stores
        dcc.Store(id="tr-auth-step", data="initial"),
        dcc.Store(id="tr-session-data", storage_type="session"),
        dcc.Store(id="tr-check-creds-trigger", data=0),
        dcc.Store(id="tr-enter-sink"),
        dcc.Interval(id="tr-auto-reconnect-interval", interval=500, max_intervals=1),  # Auto-reconnect on load

    ], className="tr-connector-content")


def create_portfolio_summary(data, lang="de"):
    """Create portfolio summary display."""
    if not data or not data.get("success"):
        return html.Div(t("tr.could_not_load", lang), className="text-muted text-center")

    portfolio = data.get("data", {})
    total_value = portfolio.get("totalValue", 0)
    total_profit = portfolio.get("totalProfit", 0)
    total_profit_pct = portfolio.get("totalProfitPercent", 0)
    cash = portfolio.get("cash", 0)
    positions = portfolio.get("positions", [])

    profit_color = "text-success" if total_profit >= 0 else "text-danger"
    profit_icon = "bi-arrow-up-right" if total_profit >= 0 else "bi-arrow-down-right"

    return html.Div([
        # Total Value
        html.Div([
            html.Div(t("tr.portfolio_value", lang), className="text-muted small"),
            html.Div(cu.fmt_eur(total_value, lang), className="fw-bold fs-4"),
        ], className="text-center mb-2"),

        # Profit/Loss
        html.Div([
            html.I(className=f"bi {profit_icon} me-1"),
            html.Span(cu.fmt_eur(total_profit, lang, signed=True), className=f"fw-medium {profit_color}"),
            html.Span(f" ({cu.fmt_pct(total_profit_pct, lang, signed=True)})", className=f"small {profit_color}"),
        ], className="text-center mb-2"),

        # Cash & Positions
        html.Div([
            html.Span(f"💰 {cu.fmt_eur(cash, lang)} {t('tr.cash', lang)}", className="small text-muted me-3"),
            html.Span(f"📊 {len(positions)} {t('tr.positions', lang)}", className="small text-muted"),
        ], className="text-center"),
    ], className="border rounded p-3 bg-light")


def register_tr_callbacks(app):
    """Register all Trade Republic connector callbacks."""
    
    # Use Dash outputs for immediate view transitions. Keeping React's component
    # state in sync lets the server callback reliably restore the form on errors.
    app.clientside_callback(
        """
        function(n_clicks, otp, lang) {
            """ + _JS_PICK + """
            if (!n_clicks || !otp || otp.length !== 4) {
                return Array(6).fill(window.dash_clientside.no_update);
            }
            return [
                {"display": "none"},
                {"display": "block"},
                "connection-status syncing",
                T.st_syncing,
                true,
                T.verifying
            ];
        }
        """,
        [Output('tr-otp-view', 'style', allow_duplicate=True),
         Output('tr-syncing-view', 'style', allow_duplicate=True),
         Output('tr-connection-status', 'className', allow_duplicate=True),
         Output('tr-status-text', 'children', allow_duplicate=True),
         Output('tr-verify-otp-btn', 'disabled', allow_duplicate=True),
         Output('tr-verify-otp-btn', 'children', allow_duplicate=True)],
        Input('tr-verify-otp-btn', 'n_clicks'),
        [State('tr-otp-input', 'value'), State('lang-store', 'data')],
        prevent_initial_call=True
    )

    # Instant switch to the syncing view on reconnect. Done via raw DOM with a
    # dummy output on purpose: the server reconnect callback has the exact
    # same single Input, and Dash's duplicate-output ids are hashed from the
    # input list, declaring these as allow_duplicate Outputs here would
    # collide with the server callback's and the renderer rejects the app.
    app.clientside_callback(
        """
        function(n_clicks, lang) {
            """ + _JS_PICK + """
            if (n_clicks) {
                var hide = document.getElementById('tr-initial-view');
                if (hide) { hide.style.display = 'none'; }
                var show = document.getElementById('tr-syncing-view');
                if (show) { show.style.display = 'block'; }
                var st = document.getElementById('tr-connection-status');
                if (st) { st.className = 'connection-status syncing'; }
                var tx = document.getElementById('tr-status-text');
                if (tx) { tx.innerText = T.st_reconnecting; }
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output('tr-reconnect-link', 'data-loading'),  # dummy output
        Input('tr-reconnect-link', 'n_clicks'),
        State('lang-store', 'data'),
        prevent_initial_call=True
    )

    app.clientside_callback(
        """
        function(n_clicks, lang) {
            """ + _JS_PICK + """
            if (!n_clicks) {
                return Array(4).fill(window.dash_clientside.no_update);
            }
            return [
                {"display": "none"},
                {"display": "block"},
                "connection-status syncing",
                T.st_refreshing
            ];
        }
        """,
        [Output('tr-connected-view', 'style', allow_duplicate=True),
         Output('tr-syncing-view', 'style', allow_duplicate=True),
         Output('tr-connection-status', 'className', allow_duplicate=True),
         Output('tr-status-text', 'children', allow_duplicate=True)],
        Input('tr-refresh-btn', 'n_clicks'),
        State('lang-store', 'data'),
        prevent_initial_call=True
    )
    # "Request code": immediately show a spinner and disable the button
    # on click so it can't be clicked again while the OTP request is in flight.
    # This callback only mutates its own button while the request is in flight;
    # returning component children here is unreliable and gets dropped.
    app.clientside_callback(
        """
        function(n_clicks, lang) {
            """ + _JS_PICK + """
            if (n_clicks > 0) {
                var btn = document.getElementById('tr-start-auth-btn');
                if (btn) {
                    btn.disabled = true;
                    btn.innerHTML = '<i class="bi bi-arrow-repeat spin me-2"></i>' + T.sending;
                }
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output('tr-start-auth-btn', 'data-loading'),  # dummy output
        Input('tr-start-auth-btn', 'n_clicks'),
        State('lang-store', 'data'),
        prevent_initial_call=True,
    )

    # Re-enable the button once the flow advances (code arrived → OTP view) or the
    # server reports an error (feedback changes). Either resets it to its default.
    app.clientside_callback(
        """
        function(step, feedback, lang) {
            """ + _JS_PICK + """
            var btn = document.getElementById('tr-start-auth-btn');
            if (btn) {
                btn.disabled = false;
                btn.textContent = T.send_code;
            }
            var status = document.getElementById('tr-initiate-status');
            if (status) { status.innerText = ''; }
            return window.dash_clientside.no_update;
        }
        """,
        Output('tr-start-auth-btn', 'data-reset'),  # dummy output
        [Input('tr-auth-step', 'data'), Input('tr-auth-feedback', 'children')],
        State('lang-store', 'data'),
        prevent_initial_call=True,
    )

    # Enter in the PIN or code field presses the button below it. A disabled
    # button ignores the click, so a request in flight is not sent twice.
    app.clientside_callback(
        """
        function(pin_enter, otp_enter) {
            var trig = window.dash_clientside.callback_context.triggered;
            if (trig.length && trig[0].value) {
                var id = trig[0].prop_id.indexOf('tr-otp-input') === 0
                    ? 'tr-verify-otp-btn' : 'tr-start-auth-btn';
                var btn = document.getElementById(id);
                if (btn) btn.click();
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output('tr-enter-sink', 'data'),
        [Input('tr-pin-input', 'n_submit'), Input('tr-otp-input', 'n_submit')],
        prevent_initial_call=True,
    )

    # ── Live sync progress ────────────────────────────────────────────────
    # Start polling progress when a request begins (send code / verify /
    # reconnect / refresh) and stop at phase boundaries. Two callbacks share
    # the interval's `disabled`; both MUST be named ClientsideFunctions from
    # assets/tr_connector.js. Inline (string) clientside callbacks are
    # registered under a key derived from the output id WITHOUT the @dup
    # suffix, so two inline allow_duplicate callbacks on the same output
    # silently overwrite each other and only the last-defined body runs for
    # both. Named functions keep their own identity. The enable callback also
    # must have ONLY click inputs: if it listened to server outputs too, Dash
    # would defer the click firing until the in-flight server callbacks
    # settle, which is exactly the window the poll needs to cover.
    app.clientside_callback(
        ClientsideFunction(namespace='trConnector', function_name='enableSyncPoll'),
        Output('tr-sync-progress-interval', 'disabled', allow_duplicate=True),
        [Input('tr-start-auth-btn', 'n_clicks'),
         Input('tr-verify-otp-btn', 'n_clicks'),
         Input('tr-reconnect-link', 'n_clicks'),
         Input('tr-refresh-btn', 'n_clicks'),
         # The header Sync button also starts a background sync (its modal
         # opens straight on the syncing view).
         Input('sync-tr-data-btn', 'n_clicks')],
        prevent_initial_call=True,
    )
    app.clientside_callback(
        ClientsideFunction(namespace='trConnector', function_name='stopSyncPoll'),
        Output('tr-sync-progress-interval', 'disabled', allow_duplicate=True),
        [Input('tr-portfolio-summary', 'children'),
         Input('tr-auth-feedback', 'children'),
         Input('tr-otp-feedback', 'children'),
         # Step transitions end a polling phase: code arrived (→ otp) or the
         # flow finished (→ connected/initial). Verify re-enables on click.
         Input('tr-auth-step', 'data')],
        prevent_initial_call=True,
    )

    @app.callback(
        [Output('tr-sync-progress-bar', 'value'),
         Output('tr-sync-progress-bar', 'label'),
         Output('tr-sync-current-step', 'children'),
         Output('tr-sync-elapsed', 'children'),
         Output('tr-initiate-status', 'children')],
        Input('tr-sync-progress-interval', 'n_intervals'),
        [State('current-user-store', 'data'), State('lang-store', 'data')],
        prevent_initial_call=True,
    )
    def update_sync_progress(_n, current_user, lang_data):
        lang = get_lang(lang_data)
        uid = auth.current_uid(current_user)
        if not uid:
            raise PreventUpdate
        from components.tr_api import get_fetch_progress
        prog = get_fetch_progress(uid)
        if not prog:
            # Fetch hasn't written progress yet (e.g. still completing login).
            return no_update, no_update, no_update, no_update, no_update
        pct = max(0, min(100, int(prog.get('pct', 0))))
        stage = tr_message(prog.get('stage', ''), lang)
        detail = tr_message(prog.get('detail', ''), lang)
        ago = max(0, int(datetime.now().timestamp() - float(prog.get('ts', 0))))
        step_line = stage + (f": {detail}" if detail else "")
        # No warning sign on it: a stage that takes a while is normal, and a
        # triangle makes a working sync look like a broken one.
        if ago >= 12:
            elapsed_line = t("tr.still_working", lang).format(s=ago)
        else:
            elapsed_line = t("tr.last_update", lang).format(s=ago)
        # The same step line also feeds the status under "Request
        # code", so the long WAF/browser phase is never a silent minute.
        return pct, f"{pct}%", step_line, elapsed_line, step_line

    # ── Background sync delivery ─────────────────────────────────────────
    # The sync itself runs in a daemon thread (start_fetch_async): holding
    # the triggering HTTP request open for it meant Azure's ~230 s gateway
    # limit killed the response with a 504 while the backend kept working,
    # and the UI hung on the last progress line forever. This callback rides
    # the same 1 s poll as the progress bar and flips the UI as soon as
    # resolve_sync_outcome says the background sync has landed.

    @app.callback(
        [Output('tr-initial-view', 'style', allow_duplicate=True),
         Output('tr-otp-view', 'style', allow_duplicate=True),
         Output('tr-syncing-view', 'style', allow_duplicate=True),
         Output('tr-connected-view', 'style', allow_duplicate=True),
         Output('tr-auth-step', 'data', allow_duplicate=True),
         Output('tr-auth-feedback', 'children', allow_duplicate=True),
         Output('tr-otp-feedback', 'children', allow_duplicate=True),
         Output('tr-connection-status', 'className', allow_duplicate=True),
         Output('tr-status-text', 'children', allow_duplicate=True),
         Output('tr-session-data', 'data', allow_duplicate=True),
         Output('tr-portfolio-summary', 'children', allow_duplicate=True),
         Output('portfolio-data-store', 'data', allow_duplicate=True),
         Output('demo-mode', 'data', allow_duplicate=True),
         # The session jar this sync leaves behind. It lives in the browser
         # now, so a refreshed one has to get back there or the next
         # reconnect resumes with a stale session.
         Output('tr-encrypted-creds', 'data', allow_duplicate=True)],
        Input('tr-sync-progress-interval', 'n_intervals'),
        [State('tr-auth-step', 'data'),
         State('current-user-store', 'data'),
         State('lang-store', 'data')],
        prevent_initial_call=True,
    )
    def deliver_sync_result(_n, step, current_user, lang_data):
        uid = auth.current_uid(current_user)
        if step != "syncing":
            code = code_step(uid, step, get_lang(lang_data))
            if code is None:
                raise PreventUpdate
            return (*code, no_update, no_update, no_update, no_update, no_update)
        if not uid:
            raise PreventUpdate
        from components.tr_api import get_cached_portfolio, take_fetch_data
        lang = get_lang(lang_data)

        marker = resolve_sync_outcome(uid)
        if marker is None:
            raise PreventUpdate

        if marker.get("success"):
            # Same-worker delivery gets the result in memory; any other worker
            # reads the portfolio cache the fetch just saved.
            portfolio_data = take_fetch_data(uid) or get_cached_portfolio(uid)
            if portfolio_data and portfolio_data.get("success"):
                # The browser gets the summary and the positions, not the
                # bulk: the store's value rides on every callback request
                # that reads it. The page loads the rest from the cache this
                # sync just wrote. See pages/portfolio_analysis._lean.
                from pages.portfolio_analysis import _lean
                lean = _lean(portfolio_data, uid)
                return (
                    {"display": "none"}, {"display": "none"}, {"display": "none"}, {"display": "block"},
                    "connected", "", "",
                    "connection-status connected", t("tr.st_connected", lang),
                    lean,
                    create_portfolio_summary(portfolio_data, lang),
                    lean,
                    False,  # Exit demo mode
                    _refreshed_reconnect_token(uid),
                )
            # The cache is written atomically, so this is a genuinely empty
            # or unreadable result rather than a read that caught it mid-write.
            marker = {"success": False, "flow": marker.get("flow"),
                      "error": "Sync finished but no data came back. Please try again."}

        if marker.get("flow") in ("refresh", "history"):
            # A failed refresh or price-history load keeps the (still valid)
            # connected session.
            return (
                {"display": "none"}, {"display": "none"}, {"display": "none"}, {"display": "block"},
                "connected", "", _tr_error_alert(marker.get("error"), lang),
                "connection-status disconnected", t("tr.st_failed", lang),
                no_update, no_update, no_update, no_update, no_update,
            )

        return (
            {"display": "block"}, {"display": "none"}, {"display": "none"}, {"display": "none"},
            "initial",
            _tr_error_alert(marker.get("error"), lang),
            "",
            "connection-status disconnected", t("tr.st_failed", lang),
            no_update, no_update, no_update, no_update, no_update,
        )

    # The same after a reload, when the window is opened again.
    @app.callback(
        [Output('tr-initial-view', 'style', allow_duplicate=True),
         Output('tr-otp-view', 'style', allow_duplicate=True),
         Output('tr-syncing-view', 'style', allow_duplicate=True),
         Output('tr-connected-view', 'style', allow_duplicate=True),
         Output('tr-auth-step', 'data', allow_duplicate=True),
         Output('tr-auth-feedback', 'children', allow_duplicate=True),
         Output('tr-otp-feedback', 'children', allow_duplicate=True),
         Output('tr-connection-status', 'className', allow_duplicate=True),
         Output('tr-status-text', 'children', allow_duplicate=True)],
        Input('tr-connect-modal', 'is_open'),
        [State('tr-auth-step', 'data'),
         State('current-user-store', 'data'),
         State('lang-store', 'data')],
        prevent_initial_call=True,
    )
    def show_code_step_on_open(is_open, step, current_user, lang_data):
        uid = auth.current_uid(current_user)
        code = is_open and code_step(uid, step, get_lang(lang_data))
        if not code:
            if is_open and uid and step == "initial":
                prepare_login(uid)
            raise PreventUpdate
        return code

    # Saved-credentials guidance. Two flavors:
    #  - server session cookies still exist → one-click silent reconnect link
    #  - only the phone number is known (e.g. server restart wiped cookies)
    #    → explain that the phone is prefilled and only PIN + a new code are
    #      needed. Previously this section simply disappeared in that case and
    #      the user faced an unexplained blank login form.
    # Reads the phone from the per-user server connection (hydrated by
    # on_vault_settled from the encrypted vault token): store values written
    # by the clientside vault restore can arrive stale in later dispatches, so
    # the tr-encrypted-creds store is deliberately NOT used here.
    def _known_phone(uid):
        try:
            from components.tr_api import get_connection
            return get_connection(uid).phone_no
        except Exception:
            return None

    @app.callback(
        [Output('tr-saved-creds-section', 'style'),
         Output('tr-reconnect-ready-alert', 'style'),
         Output('tr-reconnect-expired-alert', 'style'),
         Output('tr-saved-session-text', 'children'),
         Output('tr-reconnect-link', 'children'),
         Output('tr-reauth-hint-text', 'children')],
        [Input('tr-check-creds-trigger', 'data'),
         Input('current-user-store', 'data'),
         Input('tr-connect-modal', 'is_open')],
        State('lang-store', 'data'),
        prevent_initial_call=False
    )
    def check_saved_credentials(_, current_user, is_open, lang_data):
        lang = get_lang(lang_data)
        hidden = {"display": "none"}
        uid = auth.current_uid(current_user)
        phone = _known_phone(uid) if uid else None
        if not phone:
            return hidden, hidden, hidden, no_update, no_update, no_update
        if has_session(user_id=uid):
            return ({"display": "block"}, {"display": "block"}, hidden,
                    t("tr.saved_session", lang), t("tr.reconnect_now", lang), no_update)
        return ({"display": "block"}, hidden, {"display": "block"},
                no_update, no_update, t("tr.reauth_hint", lang).format(phone=phone))

    # Prefill the phone number so an expired session needs only the PIN and a
    # fresh code, not a full re-entry of the login form.
    @app.callback(
        Output('tr-phone-input', 'value'),
        [Input('tr-connect-modal', 'is_open'),
         Input('current-user-store', 'data')],
        State('tr-phone-input', 'value'),
        prevent_initial_call=False,
    )
    def prefill_phone(is_open, current_user, current_value):
        if current_value:
            raise PreventUpdate
        uid = auth.current_uid(current_user)
        phone = _known_phone(uid) if uid else None
        if not phone:
            raise PreventUpdate
        return phone

    @app.callback(
        Output('tr-auth-feedback', 'children', allow_duplicate=True),
        [Input('tr-phone-input', 'value'),
         Input('tr-pin-input', 'value')],
        prevent_initial_call=True
    )
    def clear_auth_feedback_on_input(phone, pin):
        if phone or pin:
            return ""
        return no_update
    
    # Handle reconnect link click
    @app.callback(
        [Output('tr-initial-view', 'style', allow_duplicate=True),
         Output('tr-otp-view', 'style', allow_duplicate=True),
         Output('tr-syncing-view', 'style', allow_duplicate=True),
         Output('tr-connected-view', 'style', allow_duplicate=True),
         Output('tr-auth-step', 'data', allow_duplicate=True),
         Output('tr-auth-feedback', 'children', allow_duplicate=True),
         Output('tr-connection-status', 'className', allow_duplicate=True),
         Output('tr-status-text', 'children', allow_duplicate=True),
         Output('tr-session-data', 'data', allow_duplicate=True),
         Output('tr-portfolio-summary', 'children', allow_duplicate=True)],
        Input('tr-reconnect-link', 'n_clicks'),
        [State('tr-encrypted-creds', 'data'),
         State('current-user-store', 'data'),
         State('lang-store', 'data')],
        prevent_initial_call=True
    )
    def handle_reconnect(n_clicks, encrypted_creds, current_user, lang_data):
        if not n_clicks:
            raise PreventUpdate

        lang = get_lang(lang_data)
        uid = auth.current_uid(current_user)
        if not uid:
            raise PreventUpdate
        result = reconnect(encrypted_creds, user_id=uid)

        if result.get("success"):
            # The sync runs in the background; deliver_sync_result picks the
            # outcome up from the progress poll. Returning now keeps this
            # request well under Azure's ~230 s gateway limit.
            _start_background_sync(uid, "reconnect")
            return (
                {"display": "none"},   # hide initial
                {"display": "none"},   # hide otp
                {"display": "block"},  # show syncing
                {"display": "none"},
                "syncing",
                "",
                "connection-status syncing",
                t("tr.st_syncing", lang),
                no_update,
                no_update
            )
        else:
            error_msg = result.get("error", "Reconnect failed")
            if result.get("needs_reauth"):
                error_msg = "Session expired - please log in again"
            
            return (
                {"display": "block"},  # show initial
                {"display": "none"},
                {"display": "none"},  # hide syncing
                {"display": "none"},
                "initial",
                _tr_error_alert(error_msg, lang),
                "connection-status disconnected",
                t("tr.not_connected", lang),
                no_update,
                no_update
            )
    
    # Main auth flow handler - also outputs to portfolio-data-store to trigger modal close
    @app.callback(
        [Output('tr-initial-view', 'style'),
         Output('tr-otp-view', 'style'),         Output('tr-syncing-view', 'style'),         Output('tr-connected-view', 'style'),
         Output('tr-auth-step', 'data'),
         Output('tr-auth-feedback', 'children'),
         Output('tr-otp-feedback', 'children'),
         Output('tr-connection-status', 'className'),
         Output('tr-status-text', 'children'),
         Output('tr-session-data', 'data'),
         Output('tr-portfolio-summary', 'children'),
         Output('tr-encrypted-creds', 'data', allow_duplicate=True),
         Output('portfolio-data-store', 'data', allow_duplicate=True),
         Output('tr-verify-otp-btn', 'disabled'),
         Output('tr-verify-otp-btn', 'children'),
         Output('demo-mode', 'data', allow_duplicate=True)],
        [Input('tr-start-auth-btn', 'n_clicks'),
         Input('tr-verify-otp-btn', 'n_clicks'),
         Input('tr-back-btn', 'n_clicks'),
         Input('tr-disconnect-btn', 'n_clicks'),
         Input('tr-refresh-btn', 'n_clicks')],
        [State('tr-phone-input', 'value'),
         State('tr-pin-input', 'value'),
         State('tr-otp-input', 'value'),
         State('tr-auth-step', 'data'),
         State('tr-encrypted-creds', 'data'),
         State('current-user-store', 'data'),
         State('lang-store', 'data')],
        prevent_initial_call=True,
    )
    def handle_auth_flow(start_clicks, verify_clicks, back_clicks, disconnect_clicks, refresh_clicks,
                         phone, pin, otp, current_step, existing_encrypted_creds, current_user, lang_data):
        triggered = ctx.triggered_id
        # Mounting the page fires this once with nothing pressed. Answering
        # that greeted everyone with "please sign in" before they did a thing.
        if not any((start_clicks, verify_clicks, back_clicks, disconnect_clicks, refresh_clicks)):
            raise PreventUpdate
        lang = get_lang(lang_data)
        uid = auth.current_uid(current_user)
        
        # Default button state (reset to normal)
        btn_disabled = False
        btn_children = _verify_btn_label(lang)
        
        # Handle disconnect
        if triggered == 'tr-disconnect-btn':
            if not uid:
                raise PreventUpdate
            disconnect(user_id=uid)
            return (
                {"display": "block"}, {"display": "none"}, {"display": "none"}, {"display": "none"},
                "initial", "", "",
                "connection-status disconnected", t("tr.not_connected", lang),
                "", no_update, None,  # Clear encrypted creds on disconnect
                no_update,  # Keep cached portfolio data
                btn_disabled, btn_children,
                no_update,
            )
        
        # Handle back button
        if triggered == 'tr-back-btn':
            if uid:
                cancel_login(uid)
            return (
                {"display": "block"}, {"display": "none"}, {"display": "none"}, {"display": "none"},
                "initial", "", "",
                "connection-status disconnected", t("tr.not_connected", lang),
                no_update, no_update, no_update,
                no_update,
                btn_disabled, btn_children,
                no_update,
            )
        
        # Handle refresh: sync runs in the background (see deliver_sync_result)
        if triggered == 'tr-refresh-btn':
            if not uid:
                raise PreventUpdate
            _start_background_sync(uid, "refresh")
            return (
                {"display": "none"}, {"display": "none"}, {"display": "block"}, {"display": "none"},
                "syncing", "", "",
                "connection-status syncing", t("tr.st_refreshing", lang),
                no_update,
                no_update,
                no_update,  # Keep existing creds
                no_update,
                btn_disabled, btn_children,
                no_update,
            )
        
        # Handle start authentication
        if triggered == 'tr-start-auth-btn':
            if not uid:
                return (
                    {"display": "block"}, {"display": "none"}, {"display": "none"}, {"display": "none"},
                    "initial",
                    _tr_error_alert(t("tr.need_login", lang), lang, "warning"),
                    "",
                    "connection-status disconnected", t("tr.not_connected", lang),
                    no_update, no_update, no_update,
                    no_update,
                    btn_disabled, btn_children,
                    no_update,
                )
            if not phone:
                return (
                    {"display": "block"}, {"display": "none"}, {"display": "none"}, {"display": "none"},
                    "initial", 
                    _tr_error_alert(t("tr.need_phone", lang), lang, "danger"),
                    "",
                    "connection-status disconnected", t("tr.not_connected", lang),
                    no_update, no_update, no_update,
                    no_update,
                    btn_disabled, btn_children,
                    no_update,
                )
            
            if not pin or len(pin) != 4:
                return (
                    {"display": "block"}, {"display": "none"}, {"display": "none"}, {"display": "none"},
                    "initial",
                    _tr_error_alert(t("tr.need_pin", lang), lang, "danger"),
                    "",
                    "connection-status disconnected", t("tr.not_connected", lang),
                    no_update, no_update, no_update,
                    no_update,
                    btn_disabled, btn_children,
                    no_update,
                )
            
            # Initiate login
            result = initiate_login(phone, pin, user_id=uid)
            
            if result.get("success"):
                return (
                    {"display": "none"}, {"display": "block"}, {"display": "none"}, {"display": "none"},
                    "otp", "", "",
                    "connection-status connecting", t("tr.st_code", lang),
                    no_update, no_update, no_update,
                    no_update,
                    btn_disabled, btn_children,
                    no_update,
                )
            else:
                return (
                    {"display": "block"}, {"display": "none"}, {"display": "none"}, {"display": "none"},
                    "initial",
                    _tr_error_alert(result.get("error", "Login failed"), lang, "danger"),
                    "",
                    "connection-status disconnected", t("tr.not_connected", lang),
                    no_update, no_update, no_update,
                    no_update,
                    btn_disabled, btn_children,
                    no_update,
                )
        
        # Handle OTP verification
        if triggered == 'tr-verify-otp-btn':
            if not uid:
                raise PreventUpdate
            if not otp or len(otp) != 4:
                return (
                    {"display": "none"}, {"display": "block"}, {"display": "none"}, {"display": "none"},
                    "otp", "",
                    _tr_error_alert(t("tr.need_code", lang), lang, "danger"),
                    "connection-status connecting", t("tr.st_code", lang),
                    no_update, no_update, no_update,
                    no_update,
                    btn_disabled, btn_children,
                    no_update,
                )
            
            # Complete login
            result = complete_login(otp, user_id=uid)

            if result.get("success"):
                # Login is done. Store the creds now; the portfolio sync
                # runs in the background (see deliver_sync_result).
                encrypted_creds = result.get("encrypted_credentials")
                _start_background_sync(uid, "verify")
                return (
                    {"display": "none"}, {"display": "none"}, {"display": "block"}, {"display": "none"},
                    "syncing", "", "",
                    "connection-status syncing", t("tr.st_syncing", lang),
                    no_update, no_update,
                    encrypted_creds,  # Store encrypted creds in browser
                    no_update,
                    btn_disabled, btn_children,
                    no_update,
                )
            else:
                return (
                    {"display": "none"}, {"display": "block"}, {"display": "none"}, {"display": "none"},
                    "otp", "",
                    _tr_error_alert(result.get("error", "Verification failed"), lang, "danger"),
                    "connection-status connecting", t("tr.st_code", lang),
                    no_update, no_update, no_update,
                    no_update,
                    btn_disabled, btn_children,
                    no_update,
                )
        
        raise PreventUpdate
