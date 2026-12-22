import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from markets import DEFAULT, Problem, Angel, quote, datekey, current, global_asset
from analytics import analyze
from book import Book, margin
from worker import Worker


class Trades(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.i = dict(
            id=DEFAULT,
            ex="COIN",
            sym="BTC/USD",
            ccy="USD",
            src="Coinbase",
            asset="Crypto",
            form="Spot",
            step=0.001,
            mult=1,
            tick=0.01,
        )
        self.b = Book(":memory:", {DEFAULT: self.i}, {})
        self.b.fx = {"rate": 80, "date": datekey()}
        self.b.s.update(slip=0, fee=0)
        self.mark(100)

    def tearDown(self):
        self.b.db.close()

    def mark(self, p, **fields):
        self.b.prices[DEFAULT] = quote(p, self.now, source="Coinbase", **fields)
        self.b.tick(self.now)

    def order(self, side="Buy", qty=1, kind="Market", **kw):
        return self.b.place(dict(key=DEFAULT, side=side, qty=qty, kind=kind, **kw), self.now)

    def test_long(self):
        self.order(qty=2)
        self.mark(110)
        self.assertAlmostEqual(self.b.values(self.now)["unreal"], 1600)
        self.order("Sell", 2)
        self.assertEqual(self.b.s["realized"], 1600)
        self.assertFalse(self.b.s["positions"])

    def test_separate_holding_and_position_notes(self):
        self.order(qty=2)
        key = self.b.values(self.now)["rows"][0]["positionId"]
        holding = "holding:" + DEFAULT
        for k in (key, holding):
            self.b.notes(dict(action="save", id=k, body="View for " + k, label="BTC"))
        self.order("Sell", 1)
        self.assertEqual(key, self.b.values(self.now)["rows"][0]["positionId"])
        self.order("Sell", 2)
        next_key = self.b.values(self.now)["rows"][0]["positionId"]
        self.assertNotEqual(key, next_key)
        self.assertFalse(self.b.notes(dict(action="get", id=next_key))["body"])
        self.assertEqual(self.b.notes(dict(action="get", id=holding))["body"], "View for " + holding)
        self.assertEqual(len(self.b.notes(dict(action="list"))), 2)
        self.b.notes(dict(action="save", id=key, body="", label="BTC"))
        self.assertEqual(len(self.b.notes(dict(action="list"))), 1)
        with self.assertRaises(Problem):
            self.b.notes(dict(action="save", id=key, body="x" * 12001, label="BTC"))

    def test_bid_ask_slippage_and_fees(self):
        self.b.s.update(slip=1, fee=2)
        self.mark(100, bid=99, ask=101)
        self.assertEqual(self.order()["price"], 101.02)
        self.assertEqual(self.order("Sell")["price"], 98.99)
        self.assertAlmostEqual(
            self.b.values(self.now)["pnl"], 80 * (98.99 - 101.02 - 0.0002 * (98.99 + 101.02))
        )

    def test_short(self):
        self.order("Sell", 3)
        self.mark(90)
        self.assertEqual(self.b.values(self.now)["pnl"], 2400)
        self.order("Buy", 2)
        self.assertEqual(self.b.s["realized"], 1600)

    def test_reversal_paid_fees(self):
        self.b.s.update(fee=10)
        self.order()
        self.mark(115)
        self.order("Sell", 3)
        self.mark(110)
        self.order("Buy", 2)
        self.assertAlmostEqual(
            sum(x["net"] for x in self.b.history("fills")), self.b.values(self.now)["pnl"]
        )

    def test_basis_partial_closes_and_fx(self):
        self.order(qty=1)
        self.b.fx["rate"] = 90
        self.mark(120)
        self.order(qty=1)
        self.order("Sell", 1)
        self.assertEqual(self.b.s["realized"], 1400)
        self.assertEqual(self.b.s["positions"][DEFAULT]["cost"], 9400)
        self.assertEqual(self.b.s["positions"][DEFAULT]["avg"], 110)

    def test_missing_or_stale_fx(self):
        self.b.fx = None
        with self.assertRaises(Problem):
            self.order()
        self.b.fx = {"rate": 80, "date": "2001-01-01"}
        with self.assertRaises(Problem):
            self.order()

    def test_stale(self):
        self.b.prices[DEFAULT]["ts"] -= 60
        with self.assertRaises(Problem):
            self.order()
        o = self.order(kind="Limit", limit=110)
        self.assertEqual(o["status"], "Open")
        self.mark(101)
        self.assertEqual(o["status"], "Filled")

    def test_reference(self):
        self.mark(100, reference=True)
        with self.assertRaises(Problem):
            self.order()

    def test_invalid_book(self):
        self.mark(100, bid=101, ask=99)
        with self.assertRaises(Problem):
            self.order()

    def test_limit_bound(self):
        self.b.s["slip"] = 100
        self.assertEqual(self.order(kind="Limit", limit=100.15)["price"], 100.15)

    def test_partial_exit_resizes_linked_pair(self):
        self.order(qty=4)
        a, b = self.b.protect(dict(key=DEFAULT, limit=110, stop=90), self.now)
        self.order("Sell", 1)
        self.assertEqual([a["qty"], b["qty"]], [3, 3])
        self.mark(111)
        self.assertEqual([a["status"], b["status"]], ["Filled", "Cancelled"])
        self.assertEqual(self.b.s["realized"], 2640)
        self.assertFalse(self.b.pending)

    def test_linked_short_stop(self):
        self.order("Sell", 2)
        a, b = self.b.protect(dict(key=DEFAULT, limit=90, stop=105), self.now)
        self.mark(110)
        self.assertEqual([a["status"], b["status"]], ["Cancelled", "Filled"])
        self.assertFalse(self.b.s["positions"])
        self.assertEqual(self.b.s["realized"], -1600)

    def test_cancel_pair(self):
        self.order()
        a, b = self.b.protect(dict(key=DEFAULT, limit=110, stop=90), self.now)
        self.b.cancel(b["id"])
        self.assertEqual([a["status"], b["status"]], ["Cancelled", "Cancelled"])

    def test_invalid_exit(self):
        self.order()
        with self.assertRaises(Problem):
            self.b.protect(dict(key=DEFAULT, limit=90, stop=110), self.now)
        with self.assertRaises(Problem):
            self.order("Sell", 2, reduce=True)
        self.assertFalse(self.b.pending)

    def test_stop_limit_gap(self):
        o = self.order(kind="Stop limit", stop=110, limit=111)
        self.mark(115)
        self.assertTrue(o["triggered"])
        self.assertFalse(self.b.s["positions"])
        self.mark(109)
        self.assertEqual(o["price"], 109)

    def test_ioc(self):
        self.assertEqual(self.order(kind="Limit", limit=95, tif="IOC")["status"], "Cancelled")

    def test_day(self):
        o = self.order(kind="Limit", limit=95, tif="DAY")
        self.b.tick(self.now + 86400)
        self.assertEqual(o["status"], "Expired")

    def test_modify(self):
        o = self.order(kind="Limit", limit=95)
        n = self.order(kind="Limit", limit=90, replace=o["id"])
        self.mark(92)
        self.assertEqual([o["status"], n["status"]], ["Replaced", "Open"])

    def test_budget_shared(self):
        self.order(qty=100)
        self.assertEqual(self.order(qty=26)["status"], "Rejected")
        self.assertEqual(self.b.values(self.now)["free"], 200000)

    def test_capital(self):
        self.b.update(dict(capital=16000, slip=0, fee=0, margin=20, rf=5))
        self.order(qty=2)
        self.assertEqual(self.b.values(self.now)["free"], 0)
        with self.assertRaises(Problem):
            self.b.update(dict(capital=32000, slip=0, fee=0, margin=20, rf=5))

    def test_malformed(self):
        for q in (0, -1, float("inf"), "NaN", "", 0.0005, 0.0011):
            with self.assertRaises(Problem):
                self.order(qty=q)
        with self.assertRaises(Problem):
            self.order(kind="Limit", limit=100.001)

    def test_futures(self):
        self.i.update(ccy="INR", mult=50, form="Future", step=1)
        self.order(qty=2)
        self.assertEqual(self.b.values(self.now)["used"], 2000)
        self.mark(120)
        self.assertEqual(self.b.values(self.now)["unreal"], 2000)

    def test_options(self):
        self.i.update(ccy="INR", mult=50, form="Option", strike=20000, step=1)
        self.assertEqual(margin(self.i, -1, 100, 1, self.b.s), 205000)
        self.assertEqual(margin(self.i, 1, 100, 1, self.b.s), 5000)
        self.order()
        self.i["expiry"] = "2000-01-01"
        with self.assertRaises(Problem):
            self.order("Sell")
        self.b.settle(DEFAULT, 0)
        self.assertEqual(self.b.s["realized"], -5000)

    def test_cash_bonds(self):
        self.i.update(ccy="INR", asset="Bonds", step=1)
        self.assertEqual(self.order("Sell")["status"], "Rejected")
        self.assertEqual(self.order()["status"], "Filled")

    def test_view_only(self):
        self.i["mult"] = None
        with self.assertRaises(Problem):
            self.order()

    def test_analytic_pairs(self):
        series = [[self.now, 100, 100]]
        for n in range(1, 31):
            _, nav, b = series[-1]
            r = 0.01 if n % 2 else -0.02
            series.append([self.now + n * 86400, nav * (1 + 2 * r), b * (1 + r)])
        m = analyze(series, [], 100, 0)
        self.assertAlmostEqual(m["beta"], 2)
        self.assertAlmostEqual(m["correlation"], 1)
        self.assertAlmostEqual(m["alpha"], 0)
        self.assertAlmostEqual(m["es95"], 0.04)
        self.assertTrue(m["cagr"] < 0)

    def test_skip_missing_days(self):
        m = analyze([(self.now, 100, None), (self.now + 864000, 50, None)], [], 100, 0)
        self.assertEqual(m["daily"], 0)
        self.assertNotIn("sharpe", m)
        self.assertEqual(m["maxDD"], -0.5)

    def test_analytic_intraday(self):
        t = int(current().replace(hour=10, minute=0).timestamp())
        m = analyze([(t, 100, None), (t + 100, 80, None), (t + 200, 101, None)], [], 100, 0)
        self.assertAlmostEqual(m["markDD"], -0.2)
        self.assertEqual(m["maxDD"], 0)

    def test_concentration(self):
        self.order()
        self.assertEqual(self.b.report(self.now)["stats"]["effective"], 1)


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.w = Worker(ROOT / "resources", Path(cls.temp.name))

    @classmethod
    def tearDownClass(cls):
        cls.w.book.db.close()
        cls.w.lockfile.close()
        cls.temp.cleanup()

    def test_universe(self):
        w = self.w
        for query, asset in [
            ("USDINR FUT", "FX"),
            ("GOLD FUT", "Commodity"),
            ("NIFTY CE", "F&O"),
            ("RELIANCE", "Equity"),
            ("GS", "Bonds"),
            ("BTC", "Crypto"),
            ("AAPL", "US"),
        ]:
            self.assertTrue(
                any(r["asset"] == asset and r["mult"] for r in w.search(query, asset)), query
            )

    def test_angel_response(self):
        a = Angel()
        a.headers = {"Authorization": "fake"}
        d = dict(
            exchange="NSE",
            tradingSymbol="RELIANCE-EQ",
            symbolToken="2885",
            ltp=1200,
            exchFeedTime="18-Dec-2026 10:00:01",
            depth=dict(buy=[dict(price=1199)], sell=[dict(price=1201)]),
        )
        k = "NSE:RELIANCE-EQ"
        with patch("markets.get", return_value=dict(status=True, data={"fetched": [d]})) as m:
            v = a.quotes([self.w.book.cat[k]])
            self.assertTrue(m.call_args.args[0].endswith("/market/v1/quote/"))
            self.assertEqual(v[k]["bid"], 1199)
            self.assertEqual(v[k]["ask"], 1201)
            self.assertEqual(current(v[k]["ts"]).hour, 10)

    def test_session_expiration(self):
        a = Angel()
        a.headers = {"Authorization": "fake"}
        with patch("markets.get", return_value=dict(status=False, errorcode="AG8001")):
            with self.assertRaises(Problem):
                a.quotes([])
        self.assertIsNone(a.headers)

    def test_provider_routing(self):
        self.assertEqual(global_asset("AAPL")["src"], "Alpaca")
        self.assertEqual(global_asset("SPY")["src"], "Alpaca")
        self.assertEqual(global_asset("NZD/USD")["src"], "Deriv")

    def test_native_payload_persistence(self):
        w = self.w
        w.book.fx = dict(date=datekey(), rate=80)
        w.ingest({DEFAULT: quote(40000, int(time.time()), source="Coinbase", bid=39999, ask=40001)})
        o = w.handle(
            dict(
                op="place",
                qty="0.001",
                limit="",
                stop="",
                key=DEFAULT,
                side="Buy",
                kind="Market",
                tif="GTC",
                reduce=False,
                replace=None,
            )
        )
        self.assertEqual(o["status"], "Filled")
        w.handle(dict(op="protect", key=DEFAULT, limit="50000", stop="35000"))
        b = Book(w.root / "ledger.sqlite", w.book.cat, {})
        self.assertEqual(len(b.pending), 2)
        self.assertEqual(b.s["positions"][DEFAULT]["qty"], 0.001)
        b.db.close()
        for name in ["orders", "fills", "marks", "report"]:
            self.assertIn(",", w.handle(dict(op="export", table=name)))
        for name in ["terminal", "analytics", "portfolio", "activity"]:
            state = w.handle(dict(op="state", tab=name))
            self.assertEqual(len(state["pending"]), 2)
            json.dumps(state, allow_nan=False)

    def test_only_read_routes(self):
        src = (ROOT / "src" / "markets.py").read_text()
        for word in ["placeOrder", "modifyOrder", "cancelOrder", "getOrderBook", "/order/"]:
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
