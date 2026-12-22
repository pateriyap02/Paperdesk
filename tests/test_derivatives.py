import csv
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from worker import Worker
from markets import Problem, angel_time, quote
from derivatives import chain_state, execute, greeks, payoff, change_basket


class Derivatives(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.w = Worker(ROOT / "resources", Path(cls.tmp.name))
        cls.now = angel_time("21-Dec-2026 10:05:00")
        cls.c = chain_state(cls.w, {}, cls.now)

    @classmethod
    def tearDownClass(cls):
        cls.w.book.db.close()
        cls.w.lockfile.close()
        cls.tmp.cleanup()

    def setUp(self):
        b = self.w.book
        b.s.update(positions={}, fees=0, realized=0, slip=0, fee=0, capital=1000000)
        b.connected = {"Angel One", "Coinbase"}
        b.prices = {}
        self.w.legs = []
        self.w.saved = {}
        with b.db:
            b.db.execute("delete from orders")
            b.db.execute("delete from fills")
        self.b = b
        self.keys = [r["CE"]["key"] for r in self.c["rows"] if 25750 <= r["k"] <= 25800]
        self.legs = [dict(key=k, side=s, qty=1) for k, s in zip(self.keys, ["Buy", "Sell"])]

    def mark(self):
        for j, k in enumerate(self.keys):
            self.b.prices[k] = dict(quote(120 - 30 * j, self.now, source="Angel One"), seen=self.now)

    def test_held_option_models(self):
        self.assertFalse(self.w.state("terminal")["models"])
        self.mark()
        underlying = self.w.idx["NFO", "NIFTY"]["spot"]
        self.b.prices[underlying] = dict(quote(25730, self.now, source="Angel One"), seen=self.now)
        execute(self.b, self.legs, "model", self.now)
        with patch("time.time", return_value=self.now):
            model = self.w.state("analytics")["models"][self.keys[0]]
        self.assertIn(underlying, self.w.hedges())
        self.assertEqual(model["underlying"], 25730)
        self.assertGreater(model["iv"], 0)
        self.assertGreater(model["days"], 1)
        self.assertFalse(model["forward"])

    def test_index(self):
        self.assertGreater(self.c["options"], 140000)
        self.assertGreater(self.c["futureCount"], 1800)
        self.assertEqual(self.c["expiry"], "2026-12-22")
        self.assertEqual(self.c["atm"], 25750)
        self.assertEqual(self.c["underlying"], 25728.55)
        self.assertEqual(self.c["stats"]["fresh"], 0)
        self.assertEqual(self.c["stats"]["oiCount"], 236)

    def test_aggregate_against_raw(self):
        z = zipfile.ZipFile(ROOT / "resources" / "fo.zip")
        with io.TextIOWrapper(z.open(z.namelist()[0])) as stream:
            rows = [
                r
                for r in csv.DictReader(stream)
                if r["TckrSymb"] == "NIFTY"
                and r["XpryDt"] == self.c["expiry"]
                and r["OptnTp"] in ("CE", "PE")
            ]

        def total(cp, k):
            return sum(float(r[k]) for r in rows if r["OptnTp"] == cp)

        m = self.c["stats"]
        self.assertEqual(m["pcr"], total("PE", "OpnIntrst") / total("CE", "OpnIntrst"))
        self.assertEqual(m["volumePcr"], total("PE", "TtlTradgVol") / total("CE", "TtlTradgVol"))

        def pain(x):
            return sum(
                max(0, (x - float(r["StrkPric"])) * (1 if r["OptnTp"] == "CE" else -1))
                * float(r["OpnIntrst"])
                for r in rows
            )

        self.assertEqual(m["pain"], min({float(r["StrkPric"]) for r in rows}, key=pain))

    def test_new_day_no_mixed_oi(self):
        self.mark()
        for k in self.keys:
            self.b.prices[k].update(oi=0, volume=0)
        c = chain_state(self.w, {}, self.now)
        self.assertEqual(c["stats"]["oiCount"], 2)
        self.assertIsNone(c["stats"]["pcr"])
        self.assertIsNone(c["stats"]["pain"])

    def test_iv_delta(self):
        v = greeks(10.450583572, 100, 100, 1, 0.05, "CE")
        self.assertAlmostEqual(v["iv"], 20, 5)
        self.assertAlmostEqual(v["delta"], 0.63683065, 6)
        self.assertAlmostEqual(v["vega"], 0.37524035, 6)
        self.assertAlmostEqual(v["gamma"], 0.01876202, 6)
        self.assertIsNone(greeks(5, 100, 80, 0.2, 0.05, "CE"))

    def test_spread_payoff(self):
        a, b = [self.b.info(k) for k in self.keys]
        p = payoff([(a, 65), (b, -65)], [120, 90], 25728)
        self.assertEqual(p["high"], 1300)
        self.assertEqual(p["low"], -1950)
        self.assertEqual(p["roots"], [25780])
        self.assertIsNone(payoff([(a, -65)], [120], 25728)["low"])

    def test_atomic_rollback(self):
        self.mark()
        self.legs[1]["qty"] = 10000
        with self.assertRaises(Problem):
            execute(self.b, self.legs, "rollback", self.now)
        self.assertFalse(self.b.s["positions"])
        self.assertEqual(self.b.s["fees"], 0)
        self.assertFalse(self.b.history("orders"))
        self.assertFalse(self.b.history("fills"))

    def test_basket_success(self):
        self.mark()
        v = execute(self.b, self.legs, "spread", self.now)
        self.assertEqual(v["count"], 2)
        fills = self.b.history("fills")
        self.assertEqual(len(fills), 2)
        self.assertEqual({r["basket"] for r in fills}, {v["basket"]})
        self.assertEqual(len(self.b.s["positions"]), 2)

    def test_strategy_notes_follow_draft_but_freeze_on_execution(self):
        self.mark()
        w = self.w
        change_basket(w, dict(action="set", legs=self.legs, newStrategy=True))
        k = w.draft_id
        text = "Expect a range.\nReview after the open."
        w.handle(dict(op="notes", action="save", id=k, label="Thesis", body=text))
        change_basket(w, dict(action="save", name="Spread note"))
        self.assertEqual(w.strategy_ids["Spread note"], k)
        change_basket(w, dict(action="set", legs=self.legs[:1]))
        self.assertNotEqual(w.draft_id, k)
        self.assertEqual(self.b.notes(dict(action="get", id=w.draft_id))["body"], text)
        change_basket(w, dict(action="load", name="Spread note"))
        self.assertEqual(w.draft_id, k)
        with patch("derivatives.time.time", return_value=self.now):
            result = change_basket(w, dict(action="execute", legs=self.legs, name="Spread note"))
        self.assertNotEqual(w.draft_id, k)
        w.handle(dict(op="notes", action="save", id=k, label="Spread note", body="Updated"))
        key = "basket:" + result["basket"]
        self.assertEqual(w.handle(dict(op="notes", action="get", id=key))["body"], text)
        self.assertNotIn(text, w.handle(dict(op="export", table="orders")))

    def test_archive_cannot_fill(self):
        with self.assertRaises(Problem):
            execute(self.b, self.legs, "old", self.now)
        self.assertFalse(self.b.history("fills"))

    def test_saved(self):
        change_basket(self.w, dict(action="set", legs=self.legs))
        change_basket(self.w, dict(action="save", name="spread"))
        with self.assertRaises(Problem):
            change_basket(self.w, dict(action="save", name="spread"))
        change_basket(self.w, dict(action="set", legs=[]))
        change_basket(self.w, dict(action="load", name="spread"))
        self.assertEqual(self.w.legs, self.legs)
        self.assertEqual(self.b.read("saved")["spread"], self.legs)

    def test_duplicate_legs(self):
        with self.assertRaises(Problem):
            change_basket(self.w, dict(action="set", legs=self.legs * 2))

    def test_segments(self):
        for ex in ["NFO", "BFO", "MCX", "CDS", "NCO", "NCDEX"]:
            c = chain_state(self.w, dict(exchange=ex), self.now)
            self.assertTrue(c["rows"] or c["futures"], ex)

    def test_export(self):
        with patch("worker.time.time", return_value=self.now):
            result = self.w.handle(dict(op="export", table="chain"))
        self.assertEqual(len(result.splitlines()), 237)
        self.assertIn("iv", result.splitlines()[0])


if __name__ == "__main__":
    unittest.main()
