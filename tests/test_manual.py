import csv
import io
import sys
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from markets import current, datekey, Problem, DEFAULT, quote
from book import Book
import manual
from cloud import backup_bytes, recover
from worker import Worker


class ManualTests(unittest.TestCase):
    def setUp(self):
        self.now = int(time.time())
        self.b = Book(":memory:", {}, {})
        self.addCleanup(self.b.db.close)
        self.today = datekey(self.now)
        self.end = datekey(self.now + 365 * 86400)
        self.fd = dict(
            kind="FD",
            name="Quarterly FD",
            start=self.today,
            maturity=self.end,
            cost=100000,
            frequency="Quarterly",
            rate="8",
        )
        self.bond = dict(
            kind="Bond",
            name="7% 2030",
            start=self.today,
            maturity=self.end,
            qty=10,
            cost=950,
            mark=980,
            face=1000,
            rate=7,
        )
        self.art = dict(
            kind="Other",
            name="=Example",
            category="Art",
            start=self.today,
            qty=2.5,
            cost=12000,
            mark=15000,
        )
        self.w = SimpleNamespace(book=self.b, lock=threading.RLock())

    def add(self, terms, **updates):
        return manual.transact(self.b, dict(terms, action="add", **updates), self.now)

    def change(self, key, action, **kw):
        return manual.transact(
            self.b,
            dict(action=action, key=key, version=self.b.s["manual"][key]["version"], **kw),
            self.now,
        )

    def test_preview_and_deposit_day_roll(self):
        changes = self.b.db.total_changes
        preview = self.add(self.fd, preview=True)
        self.assertEqual(preview["free"], 900000)
        self.assertEqual(self.b.db.total_changes, changes)
        self.assertNotIn("manual", self.b.s)
        result = self.add(self.fd)
        k = result["key"]
        self.assertEqual(self.b.values(self.now)["nav"], 1000000)
        self.assertEqual(result["row"]["maturityValue"], 108243.22)
        self.assertNotIn(k, self.b.keys())
        with self.assertRaises(Problem):
            self.b.info(k)
        midnight = current(self.now).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(
            days=1
        )
        self.assertEqual(self.b.values(midnight.timestamp() - 1)["unreal"], 0)
        self.assertGreater(self.b.values(midnight.timestamp())["unreal"], 0)
        self.now += 366 * 86400
        matured = self.b.values(self.now)
        self.assertEqual(matured["free"], 900000)
        self.assertEqual(matured["rows"][0]["price"], 108243.22)
        self.assertTrue(matured["rows"][0]["due"])
        self.change(k, "sell", sold=1, amount=108243.22)
        closed = self.b.values(self.now)
        self.assertEqual(closed["nav"], matured["nav"])
        self.assertAlmostEqual(closed["realized"], 8243.22)
        self.assertEqual(closed["free"], closed["nav"])
        self.assertFalse(closed["rows"])
        self.assertEqual(self.b.report(self.now)["stats"]["closed"], 0)
        self.assertEqual(self.b.read("manualEvents")[-1]["event"], "Redeemed")

    def test_simple_interest_early_closure(self):
        past = datekey(self.now - 365 * 86400)
        result = self.add(self.fd, start=past, frequency="Simple")
        self.assertEqual(result["row"]["price"], 108000)
        self.assertEqual(result["row"]["maturityValue"], 116000)
        k = result["key"]
        for action, kw in [("sell", dict(sold=0.25, amount=100)), ("income", dict(amount=200))]:
            with self.assertRaises(Problem):
                self.change(k, action, **kw)
        self.change(k, "sell", sold=1, amount=105000)
        self.assertEqual(self.b.values(self.now)["free"], 1005000)

    def test_bond_income_and_partial_sale(self):
        result = self.add(self.bond)
        k = result["key"]
        self.assertEqual(result["row"]["annualCoupon"], 700)
        self.assertEqual(result["row"]["maturityValue"], 10000)
        self.assertEqual(result["nav"], 1000300)
        self.assertEqual(result["free"], 990500)
        self.now += 86400
        self.change(k, "income", amount="350.00")
        self.assertEqual(self.b.values(self.now)["rows"][0]["ts"], self.now - 86400)
        with self.assertRaises(Problem):
            manual.transact(self.b, dict(action="income", key=k, version=1, amount=350), self.now)
        sold = self.change(k, "sell", sold=4, amount=4000)
        self.assertEqual(sold["realized"], 200)
        self.assertEqual(self.b.read("manualEvents")[-1]["exitPrice"], 1000)
        self.assertEqual(sold["free"], 994850)
        self.assertEqual(sold["row"]["annualCoupon"], 420)
        self.assertEqual(sold["row"]["pnl"], 180)
        self.assertEqual(self.b.values(self.now)["nav"], 1000730)
        with self.assertRaises(Problem):
            self.change(k, "edit", **self.bond)
        self.change(k, "edit", **dict(self.bond, qty=6, mark=960))
        self.assertEqual(self.b.values(self.now)["nav"], 1000610)
        self.now += 366 * 86400
        self.assertEqual(self.b.values(self.now)["rows"][0]["price"], 960)
        self.change(k, "sell", sold=6, amount=6000)
        self.assertEqual(self.b.values(self.now)["free"], 1000850)
        self.assertEqual(len(self.b.history("fills")), 0)

    def test_custom_reprice_and_reverse(self):
        k = self.add(self.art)["key"]
        self.change(k, "edit", **dict(self.art, cost=11000, mark=9000))
        account = self.b.values(self.now)
        self.assertEqual(account["nav"], 995000)
        self.assertEqual(account["free"], 972500)
        self.assertEqual(account["gross"], 22500)
        self.assertEqual(account["rows"][0]["asset"], "Art")
        self.assertEqual(self.b.report(self.now)["stats"]["largest"], 1)
        self.change(k, "void")
        self.assertEqual(self.b.values(self.now)["free"], 1000000)
        self.assertEqual(self.b.values(self.now)["nav"], 1000000)
        self.assertFalse(self.b.values(self.now)["rows"])
        self.assertEqual(self.b.read("manualEvents")[-1]["event"], "Reversed")

    def test_validation_and_capital_lock(self):
        for terms in [
            dict(self.fd, rate=-1),
            dict(self.fd, frequency="hourly"),
            dict(self.fd, cost=0),
            dict(self.fd, maturity=self.today),
            dict(self.fd, start=self.end),
            dict(self.fd, maturity="2025-02-29"),
            dict(self.bond, face=0),
            dict(self.art, name=" "),
            dict(self.art, category=""),
            dict(self.art, cost=1000000),
            dict(self.art, mark="nan"),
            dict(self.art, qty=0),
            dict(self.art, qty="1e-12"),
        ]:
            with self.subTest(terms=terms), self.assertRaises(Problem):
                self.add(terms)
        self.assertEqual(self.b.values(self.now)["free"], 1000000)
        k = self.add(self.art)["key"]
        with self.assertRaises(Problem):
            self.b.update(dict(self.b.s, capital=999999))
        with self.assertRaises(Problem):
            self.change(k, "sell", sold=3, amount=500)
        with self.assertRaises(Problem):
            self.change(k, "edit", **dict(self.art, cost=1e6))
        self.assertEqual(self.b.values(self.now)["free"], 970000)

    def test_failure_rolls_back(self):
        k = self.add(self.bond)["key"]
        with (
            patch.object(self.b, "snapshot", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            self.change(k, "income", amount=300)
        self.assertEqual(self.b.s["realized"], 0)
        self.assertEqual(self.b.read("book"), self.b.s)
        self.assertEqual(len(self.b.read("manualEvents")), 1)

    def test_backup_recovery_exports_and_risk(self):
        k = self.add(self.art)["key"]
        self.add(self.fd)
        self.change(k, "income", amount=1500)
        self.b.notes(dict(action="save", id="position:" + k, label="Art", body="Example note"))
        account = self.b.values(self.now)
        self.assertIn("Manual holdings", Worker.risk_view(self.w, dict(account=account), False)["note"])
        self.assertEqual(self.b.report(self.now)["stats"]["grossLong"], 137500)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            name = recover(backup_bytes(self.w), root)
            recovered = Book(root / "recovered" / name, {}, {})
            self.addCleanup(recovered.db.close)
            self.assertEqual(recovered.values(self.now), account)
            self.assertEqual(recovered.read("manualEvents"), self.b.read("manualEvents"))
            self.assertEqual(recovered.notes(dict(action="list"))[0]["body"], "Example note")
        for table, n in [("holdings", 2), ("manual", 3)]:
            rows = list(csv.DictReader(io.StringIO(Worker.export(self.w, table))))
            self.assertEqual(len(rows), n)
            self.assertIn("'=Example", [r["name"] for r in rows])

    def test_trading_cash_shared(self):
        self.add(self.fd, cost=999950)
        self.b.cat[DEFAULT] = dict(
            id=DEFAULT,
            ex="COIN",
            sym="BTC/USD",
            asset="Crypto",
            form="Spot",
            ccy="USD",
            src="Coinbase",
            mult=1,
            tick=0.01,
            step=0.001,
        )
        self.b.fx = dict(rate=80, date=self.today)
        self.b.prices[DEFAULT] = quote(1, self.now, source="Coinbase")
        self.b.s.update(slip=0, fee=0)
        order = dict(key=DEFAULT, side="Buy", qty=1, kind="Market")
        self.assertEqual(self.b.place(order, self.now)["status"], "Rejected")
        self.assertEqual(self.b.place(dict(order, qty=0.5), self.now)["status"], "Filled")
        self.assertEqual(self.b.values(self.now)["free"], 10)
        self.w.risk_cache = {DEFAULT: (self.today, {}, "No history")}
        self.w.risk_inflight = None
        risk = Worker.risk_view(self.w, dict(account=self.b.values(self.now), items=self.b.cat), False)
        self.assertEqual(list(risk["problems"]), [DEFAULT])
