"""Login, sync and reconnect against a stand-in for Trade Republic.

The real pytr client runs here; only the network ends at a fake server. It
enforces what the live service enforces: since November 2026 the login start
answers 400 MISSING_REQUIRED_HEADER when the device headers are absent, which
is what made every login from Apex fail. Reconnecting has to work without the PIN,
which Apex drops after the login.
"""
import asyncio
import base64
import email.message
import io
import json
import time
import types

import pytest
import requests
from urllib3.response import HTTPResponse

from components import tr_api

REQUIRED = ("X-TR-Device-Info", "X-TR-App-Version", "X-Tr-Platform")
CODE = "1234"


class FakeTradeRepublic:
    def __init__(self):
        self.session = None
        self.login_requests = []
        self.other_requests = []
        self.ws_cookies = []

    # HTTP
    def send(self, _adapter, request, **_kw):
        path = request.path_url
        status, body, cookie = self._route(path, request)
        msg = email.message.Message()
        if cookie:
            msg["Set-Cookie"] = (
                f"tr_session={cookie}; Domain=.traderepublic.com; Path=/; Secure")
        raw = HTTPResponse(body=io.BytesIO(json.dumps(body).encode()), status=status,
                           headers=dict(msg), preload_content=False,
                           original_response=types.SimpleNamespace(
                               msg=msg, isclosed=lambda: True, close=lambda: None))
        return requests.adapters.HTTPAdapter().build_response(request, raw)

    def _route(self, path, request):
        if path.startswith("/api/v1/auth/web/login"):
            self.login_requests.append(request)
            if any(not request.headers.get(h) for h in REQUIRED):
                return 400, {"errors": [{"errorCode": "MISSING_REQUIRED_HEADER"}]}, None
            if path.endswith("/login"):
                return 200, {"processId": "proc-1", "countdownInSeconds": 60}, None
            if path.endswith(f"/proc-1/{CODE}"):
                self.session = "first"
                return 200, {}, self.session
            return 401, {"errors": [{"errorCode": "VALIDATION_CODE_INVALID"}]}, None

        self.other_requests.append(request)
        if not self.session or f"tr_session={self.session}" not in request.headers.get("Cookie", ""):
            return 401, {}, None
        if path == "/api/v1/auth/web/session":
            self.session += "+"
            return 200, {}, self.session
        if path == "/api/v2/auth/account":
            return 200, {"securitiesAccountNumber": "0001"}, None
        raise AssertionError(f"unexpected request {path}")

    # Websocket
    async def connect(self, _url, ssl=None, additional_headers=None):
        self.ws_cookies.append(additional_headers["Cookie"])
        return FakeSocket(self)

    def answer(self, payload):
        kind = payload["type"]
        if kind == "compactPortfolioByType":
            assert payload["secAccNo"] == "0001"
            return {"categories": [{"categoryType": "stocks", "positions": [
                {"isin": "US0378331005", "name": "Apple", "netSize": "2",
                 "averageBuyIn": "100"}]}]}
        if kind == "cash":
            return [{"amount": 50.0, "currencyId": "EUR"}]
        if kind == "instrument":
            return {"shortName": "Apple", "typeId": "stock", "exchangeIds": ["LSX"]}
        if kind == "timelineTransactions":
            return {"cursors": {}, "items": [
                {"id": "t2", "timestamp": "2026-11-03T10:00:00.000+0000",
                 "title": "Apple", "subtitle": "Kauforder",
                 "eventType": "TRADING_TRADE_EXECUTED",
                 "icon": "logos/US0378331005/v2",
                 "amount": {"value": -200.0, "currency": "EUR"}},
                {"id": "t1", "timestamp": "2026-11-02T10:00:00.000+0000",
                 "title": "Einzahlung", "subtitle": "Einzahlung",
                 "eventType": "PAYMENT_INBOUND", "icon": "",
                 "amount": {"value": 250.0, "currency": "EUR"}}]}
        if kind == "timelineDetailV2":
            return {"id": payload["id"], "sections": [
                {"title": "Transaktion", "type": "table", "data": [
                    {"title": "Aktien", "detail": {"text": "2", "type": "text"}},
                    {"title": "Aktienkurs", "detail": {"text": "100,00 €", "type": "text"}}]}]}
        if kind == "ticker":
            return {"last": {"price": "120"}}
        raise AssertionError(f"unexpected subscription {payload}")


class FakeSocket:
    close_code = None

    def __init__(self, server):
        self.server = server
        self.queue = asyncio.Queue()

    async def send(self, text):
        verb, number, *rest = text.split(" ", 2)
        if verb == "connect":
            await self.queue.put("connected")
        elif verb == "sub":
            answer = self.server.answer(json.loads(rest[0]))
            await self.queue.put(f"{number} A {json.dumps(answer)}")

    async def recv(self):
        return await self.queue.get()


@pytest.fixture
def server(monkeypatch, tmp_path):
    fake = FakeTradeRepublic()
    monkeypatch.setattr(tr_api, "TR_CREDENTIALS_DIR", tmp_path)
    monkeypatch.setattr(tr_api, "ensure_playwright_browser", lambda: None)
    monkeypatch.setattr(tr_api, "_waf_token", (None, 0.0))
    monkeypatch.setattr(tr_api.TradeRepublicApi, "_fetch_waf_token_playwright",
                        lambda self, *a, **k: "waf")
    monkeypatch.setattr(tr_api.TRConnection, "_download_logos", lambda *a: None)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send",
                        lambda self, request, **kw: fake.send(self, request, **kw))
    monkeypatch.setattr("pytr.api.websockets.connect", fake.connect)
    return fake


def _device(request):
    return json.loads(base64.b64decode(request.headers["X-TR-Device-Info"]))


def test_login_sync_and_reconnect(server):
    conn = tr_api.TRConnection("e2e-user")

    async def first_visit():
        started = await conn._initiate_web_login("+49 151 23456789", "0000")
        assert started["success"], started
        done = await conn._complete_web_login(CODE)
        assert done["success"], done
        return await conn._fetch_all_data()

    result = asyncio.run(first_visit())
    assert result["success"], result
    data = result["data"]
    assert data["cash"] == 50.0
    assert data["investedAmount"] == 200.0
    assert data["totalValue"] == 240.0      # 2 shares at the live price of 120
    assert data["totalProfit"] == 40.0
    assert [t["shares"] for t in data["transactions"] if t["id"] == "t2"] == [2.0]

    # The same device from the login start to the code check, and nowhere else.
    start, verify = server.login_requests
    assert _device(start) == _device(verify)
    assert all("X-TR-Device-Info" not in r.headers for r in server.other_requests)

    # A later visit: only the token from the browser is left.
    token = conn.get_encrypted_credentials(conn.phone_no)
    conn._cookies_path.unlink()
    later = tr_api.TRConnection("e2e-user")

    async def next_visit():
        back = await later._reconnect(token)
        assert back["success"], back
        return await later._fetch_all_data()

    assert asyncio.run(next_visit())["data"]["totalValue"] == 240.0
    assert len(server.login_requests) == 2, "reconnect must not need a new code"


def test_a_wrong_code_is_named_as_such(server):
    conn = tr_api.TRConnection("e2e-wrong-code")

    async def visit():
        await conn._initiate_web_login("+49 151 23456789", "0000")
        return await conn._complete_web_login("9999")

    result = asyncio.run(visit())
    assert result["success"] is False
    assert "code was invalid" in result["error"]


def test_two_users_do_not_share_a_device():
    one, two = (tr_api._login_headers(u)["X-TR-Device-Info"] for u in ("a", "b"))
    assert one != two
    assert one == tr_api._login_headers("a")["X-TR-Device-Info"]


def test_a_missing_header_does_not_show_the_raw_address(server, monkeypatch):
    monkeypatch.setattr(tr_api, "_login_headers", lambda *a: {})
    conn = tr_api.TRConnection("e2e-old-client")
    result = asyncio.run(conn._initiate_web_login("+49 151 23456789", "0000"))
    assert result["success"] is False
    assert "https://" not in result["error"]
    assert "update Apex" in result["error"]


def _shows_code_field(uid, step="initial"):
    from components.tr_connector import code_step
    shown = code_step(uid, step, "de")
    return shown is not None and shown[1] == {"display": "block"} and shown[4] == "otp"


def test_the_code_field_comes_back_when_the_answer_was_lost(server):
    """The phone dropped the answer to "request code" while the user was in the
    Trade Republic app, so only the server knows that a code is out."""
    uid = "e2e-lost-answer"
    assert not _shows_code_field(uid)
    assert tr_api.initiate_login("+49 151 23456789", "0000", user_id=uid)["success"]
    assert _shows_code_field(uid)
    assert not _shows_code_field(uid, step="syncing")

    # A reconnect in between must not cost the user the code.
    conn = tr_api.get_connection(uid)
    conn.api = conn._new_api()
    assert tr_api.complete_login(CODE, user_id=uid)["success"]
    assert not _shows_code_field(uid)


def test_going_back_or_waiting_too_long_shows_the_form(server, monkeypatch):
    uid = "e2e-back"
    tr_api.initiate_login("+49 151 23456789", "0000", user_id=uid)
    tr_api.cancel_login(uid)
    assert not _shows_code_field(uid)

    tr_api.initiate_login("+49 151 23456789", "0000", user_id=uid)
    assert _shows_code_field(uid)
    monkeypatch.setattr(tr_api, "CODE_STEP_SECONDS", 0)
    assert not _shows_code_field(uid)


@pytest.fixture
def browser(server, monkeypatch):
    """Counts how often the server opens a browser; each time takes a moment."""
    opened = []

    def fetch(_self, *_a, **_k):
        time.sleep(0.3)
        opened.append(time.monotonic())
        return f"waf-{len(opened)}"

    monkeypatch.setattr(tr_api.TradeRepublicApi, "_fetch_waf_token_playwright", fetch)
    return opened


def _login(uid):
    result = tr_api.initiate_login("+49 151 23456789", "0000", user_id=uid)
    assert result["success"], result


def test_the_login_uses_the_token_prepared_when_the_window_opened(server, browser):
    tr_api.prepare_login("e2e-prepared")
    time.sleep(0.05)
    _login("e2e-prepared")      # pressed while the browser is still busy
    assert len(browser) == 1, "the login waits for the running fetch"

    started = time.monotonic()
    _login("e2e-prepared")
    assert len(browser) == 1 and time.monotonic() - started < 0.25
    assert "aws-waf-token=waf-1" in server.login_requests[-1].headers["Cookie"]


def test_an_old_token_is_replaced(browser, monkeypatch):
    _login("e2e-old-token")
    monkeypatch.setattr(tr_api, "WAF_TOKEN_SECONDS", 0)
    _login("e2e-old-token")
    assert len(browser) == 2


def test_a_refused_token_costs_one_more_fetch_and_no_error(server, browser, monkeypatch):
    route = server._route
    monkeypatch.setattr(server, "_route", lambda path, request: (
        (405, {}, None) if "aws-waf-token=waf-1" in request.headers.get("Cookie", "")
        else route(path, request)))
    _login("e2e-refused")
    assert len(browser) == 2


def test_nothing_is_prepared_while_a_code_is_out(server, browser):
    _login("e2e-code-out")
    tr_api._drop_waf_token("waf-1")
    tr_api.prepare_login("e2e-code-out")
    time.sleep(0.4)
    assert len(browser) == 1
