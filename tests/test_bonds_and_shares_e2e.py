"""End to end: bonds and certificates that carry the logo of a company's share.

Their bookings have the ISIN of the share in the icon. Only the details of a
booking name the security itself. The answers have the form of the real ones,
where a short certificate on the CAC carried the icon logos/FR0003500008/v2.
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from test_price_sources_e2e import (  # noqa: F401 (fixtures)
    BOND, FLAT, WARRANT, TradeRepublic, assert_cells, book, callbacks, day, deposit, load, market,
    mine, position, sync, yahoo)
from components.tr_api import TRConnection
from pages.portfolio_analysis import realized_profits

APPLE = "US0378331005"


class WithDetails(TradeRepublic):
    """Also answers questions about a booking and about the type of a security."""

    def __init__(self, prices, traded, types):
        super().__init__(prices)
        self.traded, self.types, self.details_asked = traded, types, []

    async def cash(self):
        self.waiting.append(("cash", {}, {}))

    async def timeline_detail_v2(self, booking):
        self.details_asked.append(booking)
        isin, shares = self.traded[booking]
        link = {"action": {"type": "instrumentDetail", "payload": isin}} if isin else {}
        self.waiting.append((f"d{booking}", {}, {"id": booking, "sections": [
            {"type": "header", "title": "Du hast investiert",
             "data": {"icon": f"logos/{APPLE}/v2"}, **link},
            {"type": "table", "title": "Transaktion", "data": [
                {"title": "Anteile", "detail": {"type": "text", "text": shares}}]}]}))
        return f"d{booking}"

    def answer(self, payload):
        if payload["type"] == "instrument":
            return {"typeId": self.types[payload["id"]], "exchanges": [{"slug": "LSX", "active": True}]}
        return super().answer(payload)


def enrich(api, bookings):
    """The steps of a sync that ask for the details of the bookings."""
    conn = TRConnection()
    conn.api, conn.is_connected = api, True
    ask = conn._ask_many
    conn._ask_many = lambda requests: ask(requests, idle=0.05)

    async def run():
        done = await conn._enrich_transactions_with_shares(bookings)
        await conn._look_up_instrument_types(done)
        return done
    return asyncio.run(run())


def booking(name, ago, title, subtitle, amount, shares=None):
    return {**book(ago, title, subtitle, amount, shares, APPLE), "id": name,
            "eventType": "ORDER_EXECUTED"}


def apple_share_and_bond(known):
    """10 shares for 1,000 € and a nominal value of 10,000 at 97 %, both with
    the logo of the share. The bond was sold 100 days ago at 92.15 %."""
    count = (lambda n: n) if known else (lambda n: None)
    bookings = [deposit(401, 10700),
                booking("share", 400, "Apple", "Kauforder", -1000, count(10)),
                booking("bond", 400, "Mai 2037", "Kauforder", -9700, count(10000)),
                booking("sale", 100, "Mai 2037", "Verkaufsorder", 9215, count(10000))]
    api = WithDetails(
        {APPLE: lambda ago: 100.0, BOND: lambda ago: 97.0 if ago >= 180 else 92.15},
        {"share": (APPLE, "10"), "bond": (BOND, "10.000,00"), "sale": (BOND, "10.000,00")},
        {BOND: "bond"})
    return api, bookings


# Known share counts are what a portfolio from before this check looks like.
@pytest.mark.parametrize("known", [False, True])
def test_a_bond_with_the_logo_of_the_share_is_not_the_share(callbacks, market, known):  # noqa: F811
    api, bookings = apple_share_and_bond(known)
    bookings = enrich(api, bookings)
    held = [{**position(BOND, 10, 1000, 100), "isin": APPLE, "name": "Apple"}]
    assert load(api, bookings, held) == 2
    payload = sync(bookings, held, cash=9215.0)

    values = {r["date"]: r["value"] for r in json.loads(payload)["data"]["history"]}
    assert values[day(300)] == pytest.approx(1000 + 9700)
    assert values[day(150)] == pytest.approx(1000 + 9215)
    assert values[day(50)] == pytest.approx(1000 + 9215)
    # 10,215 € of 10,700 €.
    assert_cells(mine(callbacks, payload), {**FLAT, "1Y": "-4,5 %", "GESAMT": "-4,5 %"})
    assert realized_profits(bookings) == [(day(100), pytest.approx(-485))]


def test_each_booking_is_asked_about_once(market):  # noqa: F811
    api, bookings = apple_share_and_bond(True)
    assert enrich(api, bookings) == enrich(api, bookings)
    assert sorted(api.details_asked) == ["bond", "sale", "share"]
    assert [isin for isin, _ in api.asked] == [BOND]


def test_a_booking_without_a_link_keeps_the_security_of_its_logo(market):  # noqa: F811
    api = WithDetails({}, {"share": (None, "10")}, {})
    bookings = [booking("share", 400, "Apple", "Kauforder", -1000, 10)]
    enrich(api, bookings)
    enrich(api, bookings)
    assert api.details_asked == ["share"]
    conn = TRConnection()
    assert list(conn._build_position_histories_from_transactions(bookings, [])) == [APPLE]


def test_an_expired_certificate_leaves_the_share_alone(market):  # noqa: F811
    bookings = [deposit(401, 1500),
                booking("share", 400, "Apple", "Kauforder", -1000, 10),
                booking("bet", 300, "Apple", "Kauforder", -500, 50),
                booking("end", 200, "Apple", "Wertlos", 0, 50)]
    api = WithDetails({}, {"share": (APPLE, "10"), "bet": (WARRANT, "50"), "end": (WARRANT, "50")},
                      {WARRANT: "derivative"})
    enrich(api, bookings)
    assert realized_profits(bookings) == [(day(200), -500)]
