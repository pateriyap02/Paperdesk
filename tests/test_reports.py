"""Offline checks on a temporary ledger, including no real orders or sign-ins."""

import math
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from analytics import analyze, reduced
from markets import DEFAULT, Problem, global_asset, public_reference
from streaming import angel_tick, coin_tick, wanted
from risk import model, closes, weights, clusters
from book import Book
from worker import Worker


class Analysis(unittest.TestCase):
    def test_clusters_require_all_pairs(self):
        groups = clusters([[1, 0.91, 0.23], [0.91, 1, 0.84], [0.23, 0.84, 1]])
        self.assertEqual(groups[0], groups[1])
        self.assertNotEqual(groups[0], groups[2])

    def test_view_only_reference(self):
        ref = {
            "meta": dict(
                symbol="AAPL", currency="USD", regularMarketPrice=234, regularMarketTime=int(time.time())
            )
        }
        with patch("markets.get", return_value={"chart": {"result": [ref]}}):
            q = public_reference(global_asset("AAPL"))
            self.assertTrue(q["reference"])
            with self.assertRaises(Problem):
                public_reference(global_asset("MSFT"))
        with tempfile.TemporaryDirectory() as d:
            w = Worker(ROOT / "resources", Path(d))
            w.handle(dict(op="select", key="TD:AAPL"))
            w.public_prices["TD:AAPL"] = q
            self.assertEqual(w.state("terminal")["items"]["TD:AAPL"]["quote"]["source"], "Yahoo Finance")
            self.assertIsNone(w.book.getq("TD:AAPL"))
            with self.assertRaises(Problem):
                w.handle(dict(op="place", qty=1, key="TD:AAPL", side="Buy", kind="Market", tif="GTC"))
            w.book.db.close()
            w.lockfile.close()

    def test_reduced_preserves_max_loss(self):
        t = int(time.time()) - 5000 * 60
        rows = [(t + i * 60, 110 if i == 3011 else 55 if i == 3012 else 100, None) for i in range(5000)]
        stats = analyze(rows, [], 100, 0)
        self.assertEqual(stats["markDD"], -0.5)
        self.assertEqual(stats["troughAt"], rows[3012][0])
        self.assertEqual(stats["peakAt"], rows[3011][0])
        self.assertIn([rows[3012][0], -0.5], stats["draw"])
        self.assertIn(rows[3011], reduced(rows))
        self.assertIsNone(stats["recoveredAt"])
        self.assertEqual(stats["worstLoss"], 55)

    def test_record_high_recovery(self):
        now = int(time.time())
        rows = [(now - (3 - j) * 86400, v, None) for j, v in enumerate((100, 120, 90, 121))]
        m = analyze(rows, [], 100, 0)
        self.assertEqual(m["markDD"], -0.25)
        self.assertEqual(m["recoveredAt"], now)
        self.assertEqual(len(m["completed"]), 2)
        self.assertEqual(len(m["returns"]), 3)

    def test_equal_risk_and_minimum_variance(self):
        mv, rp = weights([[0.04, 0], [0, 0.01]])
        self.assertAlmostEqual(mv[0], 0.2)
        self.assertAlmostEqual(rp[0], 1 / 3)
        self.assertAlmostEqual(sum(rp), 1)

    def test_common_returns(self):
        d = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(50)]
        a = {t: 100 + math.sin(i) for i, t in enumerate(d)}
        b = {t: 100 + 2 * math.cos(i) for i, t in enumerate(d[4:])}
        r = model({"a": 100, "b": -200}, {"a": a, "b": b})
        self.assertEqual(r["observations"], 45)
        self.assertAlmostEqual(r["corr"][0][0], 1)
        self.assertAlmostEqual(sum(r["contribution"]), 1)
        self.assertEqual(len(r["returns"]), 45)
        self.assertGreater(r["ewma"], 0)
        self.assertAlmostEqual(sum(r["parity"]), 1)
        self.assertLessEqual(r["mvVol"], r["vol"] + 1e-9)
        self.assertGreaterEqual(r["shortfall"], r["historical"])
        self.assertGreater(r["normal"], 0)
        self.assertIn("missing", model({"a": 10, "z": 1}, {"a": a}))
        self.assertIn("missing", model({"a": 1}, {"a": dict.fromkeys(d, 100)}))

    def test_excludes_incomplete(self):
        t = int(time.time())
        bars = [[t - 86400, 1, 1, 1, 2], [t, 1, 1, 1, 5]]
        self.assertEqual(list(closes(bars, t, "COIN").values()), [2])

    def test_read_quotes(self):
        t = int(time.time())
        packet = bytearray(379)
        packet[:4] = b"\x03\x02" + b"18"
        for offset, value in [(35, 1000 * t), (43, 15250), (131, 78), (67, 12345)]:
            struct.pack_into("<q", packet, offset, value)
        struct.pack_into("<Hqq", packet, 147, 1, 100, 15230)
        struct.pack_into("<Hqq", packet, 247, 0, 100, 15260)
        _, q = angel_tick(packet, {(2, "18"): "NFO:TEST"})
        self.assertEqual((q["bid"], q["p"], q["ask"], q["oi"], q["ts"]), (152.3, 152.5, 152.6, 78, t))
        self.assertIsNone(angel_tick(packet, {}))
        self.assertIsNone(angel_tick(packet[:110], {(2, "18"): "NFO:TEST"}))
        prod = dict(
            type="ticker",
            product_id="BTC-USD",
            time="2026-12-21T03:15:00.124Z",
            price="54000",
            best_ask="54002",
        )
        key, q = coin_tick(prod, {"BTC-USD": DEFAULT})
        self.assertEqual((key, q["ask"], q["stream"]), (DEFAULT, 54002, True))
        self.assertIsNone(coin_tick(prod, {}))

    def test_lists_and_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            w = Worker(ROOT / "resources", Path(d))
            b = w.book
            old = b.s["watch"].copy()
            b.s.pop("watchlists")
            b.s.pop("activeList")
            with b.db:
                b.save()
            b.db.close()
            w.book = b = Book(w.root / "ledger.sqlite", b.cat, {})
            self.assertEqual(old, b.s["watch"])
            b.watchlist("create", "Tech")
            w.handle(dict(op="watch", key="NSE:TCS-EQ"))
            b.watchlist("rename", "Technology")
            self.assertEqual(b.s["watch"], ["NSE:TCS-EQ"])
            self.assertIn(DEFAULT, wanted(w, "Coinbase").values())
            with self.assertRaises(Problem):
                b.watchlist("create", "technology")
            with self.assertRaises(Problem):
                b.watchlist("switch", index=-1)
            b.db.close()
            b = Book(w.root / "ledger.sqlite", b.cat, {})
            self.assertEqual(b.s["watch"], ["NSE:TCS-EQ"])
            b.watchlist("delete", index=b.s["activeList"])
            b.watchlist("switch", index=0)
            self.assertEqual(b.s["watch"], old)
            b.db.close()
            w.lockfile.close()


if __name__ == "__main__":
    unittest.main()
