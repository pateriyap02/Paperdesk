"""Offline stream, wake-up, provenance and paper execution checks."""

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from book import Book
from markets import DEFAULT, Problem, datekey, quote, kraken_bars
from streaming import kraken_tick, change, wanted
from worker import Worker


class StreamTests(unittest.TestCase):
    def test_kraken_requires_real_uncrossed_spread(self):
        symbols = {"EUR/USD": "KFX:EUR/USD"}
        row = dict(
            symbol="EUR/USD",
            timestamp="2026-12-21T12:20:12.432911Z",
            bid=1.102,
            ask=1.104,
            last=1.104,
            change=-0.002,
        )
        k, q = kraken_tick(row, symbols)
        self.assertEqual(k, "KFX:EUR/USD")
        self.assertAlmostEqual(q["p"], 1.103)
        self.assertAlmostEqual(q["prev"], 1.106)
        self.assertEqual(q["millis"] % 1000, 432)
        for bad in (dict(symbol="EUR/GBP"), dict(bid=1.2), dict(ask=0), dict(ask=None)):
            self.assertIsNone(kraken_tick({**row, **bad}, symbols))

    def test_candle_volume_and_price(self):
        payload = dict(result={"ZEURZUSD": [[123, "1", "3", "1", "2", "1.5", "763", 420]], "last": 123})
        with patch("markets.get", return_value=payload) as api:
            self.assertEqual(kraken_bars(dict(sym="EUR/USD"), 900), [[123, 1, 3, 1, 2, 763]])
            self.assertIn("interval=15", api.call_args.args[0])

    def test_messages_do_not_carry_credentials(self):
        ws = Mock()
        change(ws, "Kraken", {"EUR/USD"}, True)
        self.assertEqual(json.loads(ws.send.call_args.args[0])["params"]["event_trigger"], "bbo")
        change(ws, "Alpaca", {"MSFT", "AAPL"}, False)
        self.assertEqual(
            json.loads(ws.send.call_args.args[0]),
            dict(action="unsubscribe", quotes=["AAPL", "MSFT"]),
        )


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.w = Worker(ROOT / "resources", Path(cls.folder.name))
        cls.w.book.fx = dict(rate=84, date=datekey())

    @classmethod
    def tearDownClass(cls):
        cls.w.book.db.close()
        cls.w.lockfile.close()
        cls.folder.cleanup()

    def test_background_quote_cannot_replace_newer_tick(self):
        w = self.w
        now = int(time.time()) - 1
        w.ingest(
            {DEFAULT: dict(quote(106, now, source="Coinbase"), stream=True, millis=now * 1000 + 300)}
        )
        rev = w.revision
        for q in [
            quote(99, now),
            dict(quote(100, now), stream=True, millis=now * 1000 + 299),
            quote(450, now + 50),
        ]:
            w.ingest({DEFAULT: q})
        self.assertEqual(w.revision, rev)
        self.assertEqual(w.book.prices[DEFAULT]["p"], 106)

    def test_delta_waiter_and_changed_view(self):
        w = self.w
        state = w.handle(dict(op="state", tab="terminal"))
        request = dict(op="live", tab="terminal", after=state["revision"], view=state["view"])
        with ThreadPoolExecutor(max_workers=1) as pool:
            event = pool.submit(w.handle, request)
            w.ingest({"COIN:ETH-USD": quote(2000, time.time())})
            result = event.result(timeout=0.6)
            self.assertEqual(list(result["items"]), ["COIN:ETH-USD"])
            self.assertNotIn("fills", result)
            self.assertNotIn("account", result)
            self.assertGreater(result["revision"], state["revision"])
            w.handle(dict(op="state", tab="portfolio"))
            self.assertEqual(w.handle(request), {})

    def test_kraken_order_uses_ask_and_position_updates(self):
        w = self.w
        k = "KFX:GBP/USD"
        w.book.s["slip"] = 0
        w.book.connected.add("Kraken")
        w.ingest({k: dict(quote(1.3, time.time(), bid=1.299, ask=1.301, source="Kraken"), stream=True)})
        order = dict(op="place", key=k, side="Buy", kind="Market", qty=10)
        with self.assertRaises(Problem):
            w.handle(dict(order, qty=2))
        self.assertEqual(w.handle(order)["price"], 1.301)
        state = w.handle(dict(op="state", tab="terminal"))
        w.ingest({k: dict(quote(1.31, time.time(), bid=1.309, ask=1.311, source="Kraken"), stream=True)})
        result = w.live(state["revision"], "terminal", state["view"])
        self.assertAlmostEqual(result["account"]["unreal"], (1.31 - 1.301) * 10 * 84)
        w.book.connected.discard("Kraken")
        with self.assertRaises(Problem):
            w.handle(order)

    def test_priority_and_venues(self):
        w = self.w
        prior = w.book.s["selected"]
        try:
            w.book.s["selected"] = "TD:VTI"
            subs = wanted(w, "Alpaca")
            self.assertEqual(next(iter(subs)), "VTI")
            self.assertLessEqual(len(subs), 30)
            self.assertFalse(any("/" in sym for sym in subs))
            self.assertIn("EUR/USD", wanted(w, "Kraken"))
            rows = w.search("EUR/USD", "FX")
            self.assertEqual([row["src"] for row in rows[:2]], ["Kraken", "Deriv"])
        finally:
            w.book.s["selected"] = prior

    def test_watchlist_migration_respects_deletion(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "test.sqlite"
            b = Book(path, self.w.book.cat, {})
            lists = b.s["watchlists"]
            self.assertEqual(lists[6]["name"], "Live FX")
            groups = {r["name"]: r["keys"] for r in lists}
            self.assertIn("TD:EUR/JPY", groups["Currencies"])
            for ex in ["MCX", "NCO", "CDS", "NCDEX"]:
                keys = groups[ex + " futures"]
                self.assertTrue(keys)
                self.assertEqual(len(keys), len(set(b.info(k)["root"] for k in keys)))
                self.assertTrue(all(b.info(k)["form"] == "Future" for k in keys))
            groups["MCX futures"].pop()
            b.preset_lists()
            self.assertEqual(
                next(l["keys"] for l in lists if l["name"] == "MCX futures"), groups["MCX futures"]
            )
            b.watchlist("switch", index=6)
            b.watchlist("delete", index=6)
            b.db.close()
            b = Book(path, self.w.book.cat, {})
            self.assertNotIn("Live FX", [item["name"] for item in b.s["watchlists"]])
            b.db.close()


if __name__ == "__main__":
    unittest.main()
