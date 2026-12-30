"""
Local login / register modal and sidebar user area.

All authentication is performed client-side by assets/local_auth.js (window.apexAuth);
these callbacks only drive the UI. On success, local_auth publishes the uid and the
1s poll in components/auth.py mirrors it into current-user-store, which the rest of
the app reads. No credentials are ever sent to the server.
"""

import dash_bootstrap_components as dbc
from dash import dcc, html, Input, Output, State, no_update

from components.i18n import t, get_lang


def auth_user_area():
    """Sidebar block: a Login button when logged out; username + Logout when in."""
    return html.Div([
        # Logged in: one row, name on the left, logout on the right.
        html.Div([
            html.Div(id="current-user-label", className="sidebar-user-label"),
            dbc.Button(
                [html.I(className="bi bi-box-arrow-right me-1"), html.Span(id="logout-btn-label")],
                id="logout-btn", color="link", size="sm",
                className="sidebar-logout-btn", n_clicks=0,
            ),
        ], id="sidebar-user-row", className="sidebar-user-row", style={"display": "none"}),
        dbc.Button(
            [html.I(className="bi bi-person me-1"), html.Span(id="login-btn-label")],
            id="open-login-btn", color="link",
            className="sidebar-login-btn w-100", n_clicks=0,
        ),
    ], className="sidebar-user-area")


def _password_field(input_id, label_id, autocomplete):
    return [
        html.Label(id=label_id, htmlFor=input_id, className="auth-label"),
        dbc.Input(id=input_id, type="password", className="auth-input", autoComplete=autocomplete),
    ]


auth_modal = dbc.Modal(
    [
        dbc.ModalHeader(dbc.ModalTitle(html.Span(id="auth-modal-title")), close_button=True),
        dbc.ModalBody([
            html.P(id="auth-subtitle", className="auth-subtitle"),
            html.Div([
                html.Label(id="auth-username-label", htmlFor="auth-username", className="auth-label"),
                dbc.Input(id="auth-username", type="text", className="auth-input",
                          autoComplete="username"),
            ], className="auth-field"),
            html.Div([
                *_password_field("auth-password", "auth-password-label", "current-password"),
                html.Button(html.I(id="auth-show-icon", className="bi bi-eye"),
                            id="auth-show-btn", type="button", className="auth-show-btn", n_clicks=0),
            ], className="auth-field auth-field-password"),
            # Only when creating an account: a typo here would lock the
            # person out for good, because nobody can reset the password.
            html.Div(_password_field("auth-password2", "auth-password2-label", "new-password"),
                     id="auth-password2-field", className="auth-field", style={"display": "none"}),
            dbc.Checkbox(id="auth-stay", value=False, className="auth-stay"),
            html.Div(id="auth-error", className="auth-error", role="alert"),
            dbc.Button(id="auth-submit-btn", color="primary", className="auth-submit w-100", n_clicks=0),
            html.P(id="auth-local-note", className="auth-note"),
            html.Div([
                html.Span(id="auth-toggle-question"),
                dbc.Button(id="auth-toggle-mode", color="link", className="auth-link", n_clicks=0),
            ], className="auth-switch"),
        ]),
        # mode: "login" or "register"; error holds the last error code from local_auth.
        dcc.Store(id="auth-mode-store", data="login"),
        dcc.Store(id="auth-error-code", data=""),
        dcc.Store(id="logout-dummy"),
    ],
    id="auth-modal",
    is_open=False,
    centered=True,
    className="auth-modal",
)


def register_auth_modal_callbacks(app):
    # ── Localize labels by mode + language ───────────────────────────────
    @app.callback(
        [Output("auth-modal-title", "children"),
         Output("auth-subtitle", "children"),
         Output("auth-username-label", "children"),
         Output("auth-password-label", "children"),
         Output("auth-password2-label", "children"),
         Output("auth-password2-field", "style"),
         Output("auth-password", "autoComplete"),
         Output("auth-show-btn", "title"),
         Output("auth-stay", "label"),
         Output("auth-submit-btn", "children"),
         Output("auth-toggle-question", "children"),
         Output("auth-toggle-mode", "children"),
         Output("auth-local-note", "children"),
         Output("login-btn-label", "children"),
         Output("logout-btn-label", "children")],
        [Input("auth-mode-store", "data"), Input("lang-store", "data")],
    )
    def _labels(mode, lang_data):
        lang = get_lang(lang_data)
        is_reg = mode == "register"
        return (
            t("auth.register_title" if is_reg else "auth.login_title", lang),
            t("auth.register_sub" if is_reg else "auth.login_sub", lang),
            t("auth.username", lang),
            t("auth.password", lang),
            t("auth.password2", lang),
            {} if is_reg else {"display": "none"},
            "new-password" if is_reg else "current-password",
            t("auth.show_password", lang),
            t("auth.stay", lang),
            t("auth.create" if is_reg else "auth.sign_in", lang),
            t("auth.ask_login" if is_reg else "auth.ask_register", lang),
            t("auth.to_login" if is_reg else "auth.to_register", lang),
            t("auth.register_note" if is_reg else "auth.login_note", lang),
            t("nav.login", lang),
            t("nav.logout", lang),
        )

    # ── Render the last error code as localized text ─────────────────────
    @app.callback(
        Output("auth-error", "children"),
        [Input("auth-error-code", "data"), Input("lang-store", "data")],
    )
    def _error(code, lang_data):
        if not code:
            return ""
        lang = get_lang(lang_data)
        key = {
            "missing_fields": "auth.err_missing_fields",
            "mismatch": "auth.err_mismatch",
            "user_exists": "auth.err_user_exists",
            "no_account": "auth.err_no_account",
            "wrong_password": "auth.err_wrong_password",
            "crypto_unavailable": "auth.err_crypto",
        }.get(code, "auth.err_crypto")
        return t(key, lang)

    # ── Modal driver: open / toggle mode / submit, in one clientside callback ─
    # This is the SINGLE owner of the modal's interactive props. Dash 2.9.0 only
    # applies a clientside callback's update to a prop it owns as a *base*
    # (non-duplicate) output; updates routed through allow_duplicate from a
    # clientside callback are silently dropped. Splitting open/toggle/submit into
    # separate callbacks forced all but one writer of each prop onto
    # allow_duplicate, so toggling did nothing and the modal would not close on a
    # successful login. Consolidating here keeps every write on a base output.
    # The demo-banner "Log in" link presses open-login-btn (portfolio_analysis.py),
    # so it ends up here too.
    app.clientside_callback(
        """
        async function(open_n, submit_n, toggle_n, user_enter, pw_enter, pw2_enter,
                       mode, username, password, password2, stay) {
            var NU = window.dash_clientside.no_update;
            var ctx = window.dash_clientside.callback_context;
            var none = [NU, NU, NU, NU, NU, NU];
            if (!ctx.triggered.length || !ctx.triggered[0].value) return none;
            var trig = ctx.triggered[0].prop_id.split(".")[0];

            if (trig === "open-login-btn") {
                // The drawer on a phone would stay open behind the window.
                document.body.classList.remove("sidebar-open");
                // With no account in this browser, signing in cannot work, so
                // start with creating one. With exactly one, fill in its name.
                var names = window.apexAuth ? window.apexAuth.listAccounts() : [];
                var name = names.length === 1 ? names[0] : (username || "");
                setTimeout(function() {
                    var el = document.getElementById(name ? "auth-password" : "auth-username");
                    if (el) el.focus();
                }, 350);
                return [true, names.length ? "login" : "register", "", name, "", ""];
            }
            if (trig === "auth-toggle-mode") {
                // Flip login <-> register; keep the modal open, clear the error.
                return [NU, mode === "register" ? "login" : "register", "", NU, "", ""];
            }

            // The submit button, or Enter in one of the fields.
            if (!window.apexAuth) return [true, NU, "crypto_unavailable", NU, NU, NU];
            if (!(username || "").trim() || !password) return [true, NU, "missing_fields", NU, NU, NU];
            if (mode === "register" && password !== password2) return [true, NU, "mismatch", NU, NU, ""];
            // Deriving the key takes a moment. A second Enter meanwhile waits
            // for the same attempt instead of starting another one, which
            // would report the new account's name as taken. It cannot just
            // return no_update: Dash drops the result of the earlier call
            // once a later one exists, and the window would stay open.
            var btn = document.getElementById("auth-submit-btn");
            if (!window.__apexAuthPending) {
                if (btn) btn.classList.add("is-busy");
                window.__apexAuthPending = (mode === "register")
                    ? window.apexAuth.register(username, password, !!stay)
                    : window.apexAuth.login(username, password, !!stay);
            }
            var res = null;
            try {
                res = await window.__apexAuthPending;
            } catch (e) {
                res = null;
            }
            window.__apexAuthPending = null;
            if (btn) btn.classList.remove("is-busy");
            if (res && res.ok) {
                // Success: close the modal and clear the error and all fields.
                return [false, NU, "", "", "", ""];
            }
            // Failure: stay open, show the error, keep username, clear passwords.
            return [true, NU, (res && res.error) || "crypto_unavailable", NU, "", ""];
        }
        """,
        [Output("auth-modal", "is_open"),
         Output("auth-mode-store", "data"),
         Output("auth-error-code", "data"),
         Output("auth-username", "value"),
         Output("auth-password", "value"),
         Output("auth-password2", "value")],
        [Input("open-login-btn", "n_clicks"),
         Input("auth-submit-btn", "n_clicks"),
         Input("auth-toggle-mode", "n_clicks"),
         Input("auth-username", "n_submit"),
         Input("auth-password", "n_submit"),
         Input("auth-password2", "n_submit")],
        [State("auth-mode-store", "data"),
         State("auth-username", "value"),
         State("auth-password", "value"),
         State("auth-password2", "value"),
         State("auth-stay", "value")],
        prevent_initial_call=True,
    )

    # ── The eye: show the password; every opening starts hidden again ─────
    app.clientside_callback(
        """
        function(n, is_open, current) {
            var trig = window.dash_clientside.callback_context.triggered;
            var by_eye = trig.length && trig[0].prop_id.indexOf("auth-show-btn") === 0;
            var show = !!by_eye && current === "password";
            var type = show ? "text" : "password";
            return [type, type, show ? "bi bi-eye-slash" : "bi bi-eye"];
        }
        """,
        [Output("auth-password", "type"),
         Output("auth-password2", "type"),
         Output("auth-show-icon", "className")],
        [Input("auth-show-btn", "n_clicks"), Input("auth-modal", "is_open")],
        State("auth-password", "type"),
        prevent_initial_call=True,
    )

    # ── Logout: clear the local-auth session (poll then clears the store) ─
    app.clientside_callback(
        """
        function(n) {
            if (n && window.apexAuth) window.apexAuth.logout();
            return "";
        }
        """,
        Output("logout-dummy", "data"),
        Input("logout-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    # ── Sidebar user area: reflect login state ───────────────────────────
    app.clientside_callback(
        """
        function(uid) {
            var name = (window.apexAuth && window.apexAuth.currentUsername)
                ? window.apexAuth.currentUsername() : null;
            if (uid) {
                return [name || "", {"display": "none"}, {"display": "flex"}];
            }
            return ["", {"display": ""}, {"display": "none"}];
        }
        """,
        [Output("current-user-label", "children"),
         Output("open-login-btn", "style"),
         Output("sidebar-user-row", "style")],
        Input("current-user-store", "data"),
    )
