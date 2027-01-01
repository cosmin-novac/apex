"""/stats: the operator's view of how many people use Apex.

A plain server-rendered page outside the Dash layout, so nothing about it is
sent to visitors. It is open to whoever has APEX_STATS_KEY, and does not exist
when that variable is unset.
"""

import hashlib
import hmac
import os
from datetime import date, timedelta
from html import escape

from flask import Response, abort, redirect, request

from components.i18n import t
from core import visit_stats
from core.utils import fmt_num

COOKIE = "apex_stats"

_PAGE_NAMES = {
    "home": "stats.home",
    "compare": "nav.portfolio_analysis",
    "psim": "nav.investment_simulator",
    "backtesting": "nav.backtesting",
    "realcost": "nav.real_cost",
    "buyrent": "nav.buy_rent",
    "ranks": "nav.megacap",
    "riskbands": "nav.riskbands",
}

_CSS = """
:root { color-scheme: light; --page: #f6f6f5; --surface: #fff; --ink: #191919;
  --muted: #666; --line: #e4e4e2; --bar: #257de0;
  --rest: #9dc8f7; }
@media (prefers-color-scheme: dark) { :root { color-scheme: dark; --page: #111;
  --surface: #191919; --ink: #efefef; --muted: #9c9c9c; --line: #333; --bar: #338ced; --rest: #0f4a96; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink);
  font: 16px/1.5 Inter, system-ui, sans-serif; }
main { max-width: 860px; margin: 0 auto; padding: 32px 16px 48px; }
h1 { font-size: 1.5rem; margin: 0 0 20px; }
h2 { font-size: 1rem; margin: 0 0 16px; }
.tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
.card { background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
  padding: 20px; margin-bottom: 12px; }
.tile span { display: block; color: var(--muted); font-size: .875rem; }
.tile em { font-style: normal; color: var(--muted); font-size: .875rem; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 16px; margin: -8px 0 16px; color: var(--muted);
  font-size: .875rem; }
.legend i { display: inline-block; width: 10px; height: 10px; margin-right: 6px;
  border-radius: 2px; background: var(--bar); } .legend .rest { background: var(--rest); }
.tile strong { font-size: 2rem; font-weight: 600; line-height: 1.2; }
.plot { display: grid; grid-template-columns: auto 1fr; column-gap: 8px; }
.scale { position: relative; min-width: 1.5em; color: var(--muted); font-size: .75rem;
  text-align: right; }
.scale span { position: absolute; right: 0; transform: translateY(-50%); }
.scale .top { top: 0; } .scale .zero { top: 100%; }
.scale i { visibility: hidden; font-style: normal; }
.days { display: flex; height: 160px; border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line); }
.day { flex: 1; position: relative; display: flex; flex-direction: column;
  align-items: center; justify-content: flex-end; outline: none; }
.day b { width: calc(100% - 2px); max-width: 24px; background: var(--bar); }
.day b.rest { background: var(--rest); }
.day b.rest + b { box-shadow: inset 0 2px var(--surface); }
.day b:first-child { border-radius: 4px 4px 0 0; }
.day span { display: none; position: absolute; bottom: 100%; z-index: 1; margin-bottom: 4px;
  padding: 4px 8px; border-radius: 6px; background: var(--ink); color: var(--surface);
  font-size: .8125rem; white-space: nowrap; }
.day:hover span, .day:focus span { display: block; }
.day:nth-child(-n+8) span { left: 0; } .day:nth-last-child(-n+8) span { right: 0; }
.day:hover, .day:focus { background: var(--line); }
.ends { grid-column: 2; display: flex; justify-content: space-between; color: var(--muted);
  font-size: .8125rem; margin-top: 6px; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { padding: 8px 0; border-bottom: 1px solid var(--line); text-align: right; }
th { color: var(--muted); font-size: .875rem; font-weight: 500; }
th:first-child, td:first-child { text-align: left; }
th + th, td + td { padding-left: 16px; }
.share { width: 40%; } .share b { display: block; height: 12px; background: var(--bar);
  border-radius: 0 4px 4px 0; }
details { margin-top: 16px; } summary { cursor: pointer; color: var(--muted); }
p { margin: 0 0 8px; color: var(--muted); font-size: .875rem; }
form { max-width: 360px; } label { display: block; margin-bottom: 6px; }
input, button { width: 100%; padding: 10px 12px; border-radius: 8px; font: inherit; }
input { border: 1px solid var(--muted); background: var(--surface); color: var(--ink); }
button { margin-top: 12px; border: 0; background: #1b64be; color: #fff; cursor: pointer; }
.error { color: var(--ink); font-size: 1rem; }
@media (max-width: 560px) { .tiles { grid-template-columns: 1fr; gap: 0; }
  .share { width: 25%; } }
"""


def _token(key: str) -> str:
    return hmac.new(key.encode(), b"apex-stats", hashlib.sha256).hexdigest()


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _fmt_day(day: str, lang: str) -> str:
    d = date.fromisoformat(day)
    return d.strftime("%d.%m.%Y" if lang == "de" else "%d/%m/%Y")


def _document(body: str, lang: str, status: int = 200) -> Response:
    title = escape(t("stats.title", lang))
    resp = Response(
        f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>{_CSS}</style></head>"
        f"<body><main><h1>{title}</h1>{body}</main></body></html>",
        status=status, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


def _login(lang: str, wrong: bool = False) -> Response:
    error = f'<p class="error" role="alert">{escape(t("stats.wrong_key", lang))}</p>' if wrong else ""
    return _document(
        f'<form method="post" class="card">{error}'
        f'<label for="key">{escape(t("stats.key", lang))}</label>'
        '<input id="key" name="key" type="password" autocomplete="current-password" required autofocus>'
        f'<button>{escape(t("stats.show", lang))}</button></form>',
        lang, 403 if wrong else 200)


def _dashboard(lang: str) -> Response:
    def tx(key):
        return escape(t(key, lang))

    def num(value):
        return fmt_num(value, lang, 0)

    totals = visit_stats.daily_totals()
    last = date.fromisoformat(visit_stats.today())
    days = [(last - timedelta(days=n)).isoformat() for n in range(29, -1, -1)]
    visits = [totals.get(day, {}).get("visits", 0) for day in days]
    used = [visit_stats.used(totals.get(day, {})) for day in days]
    syncs = [totals.get(day, {}).get("syncs") for day in days]
    sync_days = [day for day, n in zip(days, syncs) if n is not None]
    estimated = [day for day in days if day in totals and "used" not in totals[day]]

    tiles = "".join(
        f'<div class="card tile"><span>{tx(key)}</span><strong>{num(sum(used[-n:]))}</strong>'
        f'<br><em>{tx("stats.of_visits").format(n=num(sum(visits[-n:])))}</em>'
        f'<br><em>{tx("stats.synced").format(n=num(sum(s or 0 for s in syncs[-n:])))}</em></div>'
        for key, n in (("stats.today", 1), ("stats.last_7", 7), ("stats.last_30", 30)))

    top = max(visits) or 1
    bars = "".join(
        '<div class="day" tabindex="0">'
        + (f'<b class="rest" style="height:{100 * (n - u) / top:.1f}%"></b>' if n > u else "")
        + (f'<b style="height:{100 * u / top:.1f}%"></b>' if u else "")
        + f'<span>{_fmt_day(day, lang)}: {tx("stats.tip").format(used=num(u), n=num(n))}</span></div>'
        for day, n, u in zip(days, visits, used))
    rows = "".join(f"<tr><td>{_fmt_day(day, lang)}</td><td>{num(u)}</td><td>{num(n)}</td>"
                   f"<td>{'-' if s is None and n else num(s or 0)}</td></tr>"
                   for day, n, u, s in reversed(list(zip(days, visits, used, syncs))))
    legend = (f'<div class="legend"><span><i></i>{tx("stats.did_use")}</span>'
              f'<span><i class="rest"></i>{tx("stats.only_opened")}</span></div>')
    chart = (
        f'<section class="card"><h2>{tx("stats.per_day")}</h2>{legend}<div class="plot">'
        f'<div class="scale"><i>{num(top)}</i><span class="top">{num(top)}</span>'
        f'<span class="zero">0</span></div><div class="days">{bars}</div>'
        f'<div class="ends"><span>{_fmt_day(days[0], lang)}</span>'
        f"<span>{_fmt_day(days[-1], lang)}</span></div></div>"
        f'<details><summary>{tx("stats.table")}</summary><table><tr><th>{tx("stats.day")}</th>'
        f'<th>{tx("stats.did_use")}</th><th>{tx("stats.visitors")}</th>'
        f'<th>{tx("stats.did_sync")}</th></tr>{rows}</table></details></section>')

    pages = []
    for page in visit_stats.PAGES:
        counts = [totals.get(day, {}).get("pages", {}).get(page, (0, 0)) for day in days]
        pages.append((sum(c[0] for c in counts), sum(c[1] for c in counts), page))
    pages.sort(key=lambda row: row[:2], reverse=True)
    most = pages[0][0] or 1
    page_rows = "".join(
        f"<tr><td>{tx(_PAGE_NAMES[page])}</td>"
        f'<td class="share"><b style="width:{100 * opened / most:.1f}%"></b></td>'
        f"<td>{num(opened)}</td><td>{num(used)}</td></tr>"
        for opened, used, page in pages)
    table = (f'<section class="card"><h2>{tx("stats.per_page")}</h2><table>'
             f'<tr><th>{tx("stats.page")}</th><th></th><th>{tx("stats.opened")}</th>'
             f'<th>{tx("stats.used")}</th></tr>{page_rows}</table></section>')

    since = (tx("stats.since").format(date=_fmt_day(next(iter(totals)), lang))
             if totals else tx("stats.empty"))
    if estimated:
        since += " " + tx("stats.at_least").format(date=_fmt_day(estimated[-1], lang))
    if sync_days and sync_days[0] != next(iter(totals)):
        since += " " + tx("stats.sync_since").format(date=_fmt_day(sync_days[0], lang))
    # The operator's own visits would drown out everybody else's.
    skip = '<script>try{localStorage.setItem("apex.skipVisits","1")}catch(e){}</script>'
    return _document(f'<div class="tiles">{tiles}</div>{chart}{table}'
                     f'<p>{since}</p><p>{tx("stats.note")}</p>{skip}', lang)


def register_stats_routes(server) -> None:
    """Attach POST /api/visit and /stats to the Flask server."""

    @server.route("/api/visit", methods=["POST"])
    def _visit():  # noqa: ANN202 - Flask view
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return "", 400
        try:
            visit_stats.record(str(data.get("page")), str(data.get("event")),
                               visit_stats.client_ip(), request.headers.get("User-Agent", ""))
        except (OSError, ValueError) as exc:
            # Counting must never get in a visitor's way.
            visit_stats.log.warning("Visit not counted: %s", exc)
        return "", 204

    @server.route("/stats", methods=["GET", "POST"])
    def _stats():  # noqa: ANN202 - Flask view
        key = os.environ.get("APEX_STATS_KEY")
        if not key:
            abort(404)
        lang = "en" if request.args.get("lang") == "en" else "de"
        if request.method == "POST":
            if not _same(request.form.get("key", ""), key):
                return _login(lang, wrong=True)
            resp = redirect(f"/stats?lang={lang}", 303)
            resp.set_cookie(COOKIE, _token(key), max_age=180 * 86400, path="/stats",
                            httponly=True, samesite="Strict",
                            secure=request.headers.get("X-Forwarded-Proto", request.scheme) == "https")
            return resp
        if not _same(request.cookies.get(COOKIE, ""), _token(key)):
            return _login(lang)
        return _dashboard(lang)
