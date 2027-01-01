"""Visit counting end to end: a browser's report goes in through the HTTP
endpoint, the numbers come out on /stats, and no trace of a person is left once
the day is over."""

import json
import re
import sys
from pathlib import Path

import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from components.i18n import t
from components import tr_api
from core import visit_stats
from pages.stats import _PAGE_NAMES, register_stats_routes

ROOT = Path(__file__).resolve().parents[1]
FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
KEY = "a-long-random-key"


@pytest.fixture
def site(monkeypatch, tmp_path):
    monkeypatch.setenv("APEX_STATS_DIR", str(tmp_path / "stats"))
    monkeypatch.setenv("APEX_STATS_KEY", KEY)
    monkeypatch.setattr(visit_stats, "_seen", {"path": None, "lines": set()})
    server = Flask(__name__)
    register_stats_routes(server)

    class Site:
        dir = tmp_path / "stats"

        def day(self, day):
            monkeypatch.setattr(visit_stats, "today", lambda: day)

        def visit(self, ip, page="compare", event="open", ua=FIREFOX):
            return server.test_client().post(
                "/api/visit", json={"page": page, "event": event},
                headers={"X-Forwarded-For": ip, "User-Agent": ua})

        def stats(self, lang="de"):
            client = server.test_client()
            client.post("/stats", data={"key": KEY})
            return client.get(f"/stats?lang={lang}").get_data(as_text=True)

        client = staticmethod(server.test_client)

    Site.server = server

    site = Site()
    site.day("2026-12-26")
    return site


def _tiles(html):
    """Visits today, in 7 and in 30 days."""
    return re.findall(r"Besuche insgesamt: (\d+)", html)


def _used(html):
    """People who used Apex today, in 7 and in 30 days."""
    return re.findall(r"<strong>(.*?)</strong>", html)


def _page_row(html, name):
    return re.search(rf"<td>{re.escape(name)}</td>.*?<td>(\d+)</td><td>(\d+)</td>", html).groups()


def test_a_person_counts_once_per_day_and_again_the_next_day(site):
    site.visit("1.1.1.1:5001")
    site.visit("1.1.1.1:5002")              # same person, new connection
    site.visit("1.1.1.1:5003", event="use")
    site.visit("2.2.2.2:5001", page="buyrent")
    site.day("2026-12-27")
    site.visit("1.1.1.1:5004")

    html = site.stats()
    assert _tiles(html) == ["1", "3", "3"]
    assert _page_row(html, "Portfolio-Analyse") == ("2", "1")
    assert _page_row(html, "Kaufen oder Mieten") == ("1", "0")
    assert _page_row(html, "Backtesting") == ("0", "0")
    assert _used(html) == ["0", "1", "1"]
    assert "26.12.2026: 1 benutzt, 2 Besucher" in html
    assert "27.12.2026: 0 benutzt, 1 Besucher" in html


def test_somebody_who_used_two_pages_is_one_user(site):
    for page in ("compare", "buyrent"):
        site.visit("1.1.1.1", page=page)
        site.visit("1.1.1.1", page=page, event="use")
    site.visit("2.2.2.2", page="backtesting", event="use")
    site.visit("3.3.3.3", page="home")
    site.visit("3.3.3.3", page="home", event="use")   # only a link to a page
    html = site.stats()
    assert _used(html) == ["2", "2", "2"] and _tiles(html) == ["3", "3", "3"]
    assert "Mindestwert" not in html

    site.day("2026-12-27")                            # the same from totals.json
    assert _used(site.stats()) == ["0", "2", "2"]


def _sync(site, monkeypatch, tmp_path, ip, works=True, uid="u"):
    """A sync started from a visitor's request, as the page's callbacks do."""
    monkeypatch.setattr(tr_api, "TR_CREDENTIALS_DIR", tmp_path / "pytr")
    monkeypatch.setattr(tr_api, "fetch_all_data", lambda **kw: {"success": works})
    with site.server.test_request_context(
            headers={"X-Forwarded-For": ip, "User-Agent": FIREFOX}):
        tr_api.start_fetch_async(uid, flow="refresh")
    tr_api._BG_FETCH_THREADS[uid].join(10)
    assert tr_api.consume_fetch_result(uid)["success"] is works


def _synced(html):
    return re.findall(r"Portfolio synchronisiert: (\d+)", html)


def test_people_who_sync_count_once_per_day(site, monkeypatch, tmp_path):
    for ip in ("1.1.1.1:5001", "2.2.2.2", "3.3.3.3"):
        site.visit(ip)
    _sync(site, monkeypatch, tmp_path, "1.1.1.1:5002")
    _sync(site, monkeypatch, tmp_path, "1.1.1.1:5003")
    _sync(site, monkeypatch, tmp_path, "2.2.2.2", works=False)
    html = site.stats()
    assert _synced(html) == ["1", "1", "1"]
    assert _used(html)[0] == "1" and _tiles(html)[0] == "3"
    assert _page_row(html, "Portfolio-Analyse") == ("3", "0")

    site.day("2026-12-27")
    assert _synced(site.stats()) == ["0", "1", "1"]


def test_the_operators_own_sync_is_left_out(site, monkeypatch, tmp_path):
    """Their browser reports no visit, so the server does not know them."""
    _sync(site, monkeypatch, tmp_path, "9.9.9.9")
    assert _synced(site.stats()) == ["0", "0", "0"]


def test_a_sync_works_when_it_cannot_be_counted(site, monkeypatch, tmp_path):
    (tmp_path / "a-file").write_text("")
    monkeypatch.setenv("APEX_STATS_DIR", str(tmp_path / "a-file" / "stats"))
    _sync(site, monkeypatch, tmp_path, "1.1.1.1")


def test_a_browser_cannot_report_a_sync(site):
    site.visit("1.1.1.1")
    site.visit("1.1.1.1", event="sync")
    assert _synced(site.stats()) == ["0", "0", "0"]


def test_days_closed_before_the_number_existed_show_a_minimum(site):
    site.dir.mkdir()
    (site.dir / "totals.json").write_text(json.dumps({"2026-12-25": {
        "visits": 5, "pages": {"home": [5, 4], "compare": [3, 2], "buyrent": [2, 1]}}}))
    site.visit("1.1.1.1", event="use")
    html = site.stats()
    assert _used(html) == ["1", "3", "3"] and _tiles(html) == ["1", "6", "6"]
    assert "Bis zum 25.12.2026" in html
    assert "synchronisieren, zählt Apex seit dem 26.12.2026" in html
    assert "<td>25.12.2026</td><td>2</td><td>5</td><td>-</td>" in html


def test_days_fall_out_of_the_seven_and_thirty_day_windows(site):
    for day in ("2026-11-26", "2026-11-27", "2026-12-19", "2026-12-20", "2026-12-26"):
        site.day(day)
        site.visit("1.1.1.1")
    assert _tiles(site.stats()) == ["1", "2", "4"]


def test_nothing_about_a_person_is_left_after_the_day(site):
    site.visit("1.1.1.1")
    on_disk = b"".join(p.read_bytes() for p in site.dir.iterdir())
    assert b"1.1.1.1" not in on_disk and b"Firefox" not in on_disk

    site.day("2026-12-27")
    site.visit("2.2.2.2")
    assert sorted(p.name for p in site.dir.iterdir()) == [
        "2026-12-27.log", "2026-12-27.salt", "totals.json"]
    assert json.loads((site.dir / "totals.json").read_text()) == {
        "2026-12-26": {"visits": 1, "used": 0, "syncs": 0, "pages": {"compare": [1, 0]}}}


def test_the_count_survives_a_restart(site, monkeypatch):
    site.visit("1.1.1.1")
    monkeypatch.setattr(visit_stats, "_seen", {"path": None, "lines": set()})
    site.visit("1.1.1.1")
    site.visit("2.2.2.2")
    assert _tiles(site.stats())[0] == "2"


def test_bots_and_unknown_pages_are_not_counted(site):
    site.visit("1.1.1.1", ua="Mozilla/5.0 (compatible; Googlebot/2.1)")
    site.visit("1.1.1.1", ua="")
    site.visit("1.1.1.1", page="impressum")
    site.visit("1.1.1.1", page="compare open\nx")
    assert site.client().post("/api/visit", data="[]").status_code == 400
    assert "Bisher wurde niemand gezählt." in site.stats()


def test_a_flood_stops_at_the_daily_limit(site, monkeypatch):
    monkeypatch.setattr(visit_stats, "MAX_LINES_PER_DAY", 3)
    for n in range(10):
        site.visit(f"1.1.1.{n}")
    assert _tiles(site.stats())[0] == "3"


def test_a_visitor_never_sees_a_storage_error(site, monkeypatch, tmp_path):
    blocked = tmp_path / "a-file"
    blocked.write_text("")
    monkeypatch.setenv("APEX_STATS_DIR", str(blocked / "stats"))
    assert site.visit("1.1.1.1").status_code == 204


def test_the_numbers_need_the_key(site, monkeypatch):
    client = site.client()
    assert "<strong>" not in client.get("/stats").get_data(as_text=True)
    wrong = client.post("/stats", data={"key": "falsch-ä"})
    assert wrong.status_code == 403
    assert "Set-Cookie" not in wrong.headers

    ok = client.post("/stats", data={"key": KEY},
                     headers={"X-Forwarded-Proto": "https"})
    cookie = ok.headers["Set-Cookie"]
    assert KEY not in cookie
    assert "HttpOnly" in cookie and "Secure" in cookie

    monkeypatch.delenv("APEX_STATS_KEY")
    assert client.get("/stats").status_code == 404


def test_page_keys_match_the_app_and_have_names_in_both_languages():
    source = (ROOT / "main.py").read_text()
    routed = set(re.findall(r'^    \("(\w+)",\s+\S.*\(".*\)\),$', source, re.M))
    assert routed == set(visit_stats.PAGES) | {"impressum", "privacy"}
    for page in visit_stats.PAGES:
        for lang in ("de", "en"):
            assert t(_PAGE_NAMES[page], lang) != _PAGE_NAMES[page]
