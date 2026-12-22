"""Exercise market data adapters, never using a real account, network or ledger."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from brokers import (
    ALPACA,
    Session,
    authenticate,
    candles,
    stock_quote,
    snapshots,
    timestamp,
)
from markets import Problem, global_asset, quote, datekey
from worker import Worker
from streaming import stream
from fx_feed import read_bars, tick_price, history_request, DERIV

STOCK = Session(ALPACA, "test-id", "mock-secret")
TIME = "2026-12-18T18:16:00.987654321Z"
BBO = dict(t=TIME, ap=120.4, bp=120.2)
PRICE = dict(symbol="frxNZDUSD", epoch=int(time.time()), bid=0.6321, ask=0.6323)


class Protocol(unittest.TestCase):
    def test_precision(self):
        self.assertEqual(timestamp(TIME) % 10**9, 987654321)
        self.assertEqual(timestamp(TIME[:-11] + "Z") % 10**9, 0)
        self.assertAlmostEqual(stock_quote(BBO)["p"], 120.3)
        self.assertIsNone(stock_quote(dict(BBO, ap=100)))

    def test_fx_tick(self):
        daily = [[0, 0, 0, 0, 0.6, None], [PRICE["epoch"] - 1, 0.63, 0.6321, 0.63, 0.63, None]]
        q = tick_price(PRICE, daily)
        self.assertAlmostEqual(q["p"], 0.6322)
        self.assertAlmostEqual(q["high"], 0.6322)
        self.assertEqual(q["prev"], 0.6)
        self.assertTrue(q["stream"])
        self.assertIsNone(tick_price(dict(PRICE, ask=0.5), None))
        self.assertIsNone(tick_price(dict(PRICE, bid=None), None))

    def test_fx_bars_validate_pair_and_interval(self):
        echo = history_request("frxNZDUSD", 3600, 300, 109)
        r = dict(echo_req=echo, candles=[dict(epoch=100, open=50, high=53, low=48, close=51)])
        self.assertEqual(read_bars(r, "frxNZDUSD", 3600), [[100, 50, 53, 48, 51, None]])
        for pair, sec in [("frxNZDUSD", 60), ("frxEURUSD", 3600)]:
            with self.assertRaises(Problem):
                read_bars(r, pair, sec)
        with self.assertRaises(Problem):
            history_request("frxUSDINR", 60, 10, 1)
        r["candles"][0]["high"] = 47
        with self.assertRaises(Problem):
            read_bars(r, "frxNZDUSD", 3600)

    @patch("brokers.get")
    def test_snapshot_provenance(self, get):
        get.return_value = {
            "SPY": {"latestQuote": BBO, "dailyBar": {"h": 130, "v": 555}, "prevDailyBar": {"c": 124}},
            "INVALID": {"latestQuote": BBO},
        }
        qs = snapshots(STOCK, [global_asset("SPY"), global_asset("NZD/USD")])
        self.assertEqual(list(qs), ["TD:SPY"])
        self.assertEqual(qs["TD:SPY"]["prev"], 124)
        self.assertEqual(qs["TD:SPY"]["volume"], 555)
        self.assertEqual(qs["TD:SPY"]["source"], ALPACA)
        self.assertFalse(qs["TD:SPY"]["stream"])
        self.assertIn("symbols=SPY&feed=iex", get.call_args.args[0])
        self.assertNotIn(STOCK.secret, get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["headers"]["APCA-API-SECRET-KEY"], STOCK.secret)

    @patch("brokers.get")
    def test_candles(self, get):
        bar = dict(o=50, h=53, l=48, c=51)
        get.return_value = {"symbol": "AAPL", "bars": [dict(bar, t=TIME, v=9)]}
        self.assertEqual(candles(STOCK, global_asset("AAPL"), 60)[0][1:], [50, 53, 48, 51, 9])
        self.assertIn("feed=iex", get.call_args.args[0])
        with self.assertRaises(Problem):
            candles(STOCK, global_asset("SPY"), 60)

    def test_bad_config_never_sent(self):
        with patch("brokers.get") as get:
            for provider in [ALPACA, DERIV]:
                with self.assertRaises(Problem):
                    authenticate(provider, ("abc\n123", "abcdefghijkl"))
            get.assert_not_called()


class Flow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.w = Worker(ROOT / "resources", Path(cls.temp.name))
        cls.w.book.fx = dict(rate=85, date=datekey())

    @classmethod
    def tearDownClass(cls):
        cls.w.book.db.close()
        cls.w.lockfile.close()
        cls.temp.cleanup()

    def setUp(self):
        self.w.connections.sessions[ALPACA] = STOCK
        self.w.book.connected.add(ALPACA)

    def test_fx_cross(self):
        w = self.w
        b = w.book
        b.connected.add(DERIV)
        i = b.info("TD:EUR/JPY")
        now = int(time.time())
        w.ingest({i["id"]: tick_price(dict(epoch=now, bid=152, ask=152), None)})
        self.assertEqual(b.ready(i, now), "Waiting for FX conversion")
        w.ingest({"TD:USD/JPY": tick_price(dict(epoch=now, bid=150, ask=150), None)})
        self.assertFalse(b.ready(i, now))
        self.assertAlmostEqual(b.rate(i), 85 / 150)
        self.assertAlmostEqual(b.price_gain(i, 152, b.rate(i), dict(avg=151)), 85 / 150)
        self.assertTrue(b.ready(i, now + 60))
        self.assertEqual(b.info("TD:XAU/USD")["asset"], "Commodity")
        self.assertEqual(w.search("palladium", "Commodity")[0]["sym"], "XPD/USD")
        self.assertEqual(b.info("TD:XAG/USD")["tick"], 0.0001)

    def test_stock_socket(self):
        ws = Mock(status=101)
        ws.recv.side_effect = [
            '[{"T":"success","msg":"connected"}]',
            '[{"T":"success","msg":"authenticated"}]',
        ]
        stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        lib = Mock()
        lib.create_connection.return_value = ws
        lib.ABNF.OPCODE_PONG = 10
        lib.ABNF.OPCODE_PING = 9
        lib.ABNF.OPCODE_CLOSE = 8
        lib.WebSocketTimeoutException = TimeoutError
        ws.recv_data.side_effect = [
            (1, json.dumps([dict(BBO, t=stamp, T="q", S="SPY"), dict(BBO, t=stamp, T="q", S="BAD")])),
            (8, b""),
        ]
        with (
            patch("streaming.client", return_value=lib),
            patch("streaming.time.sleep", side_effect=KeyboardInterrupt),
        ):
            with self.assertRaises(KeyboardInterrupt):
                stream(self.w, ALPACA)
        self.assertEqual(
            lib.create_connection.call_args.args[0], "wss://stream.data.alpaca.markets/v2/iex"
        )
        self.assertIn("SPY", json.loads(ws.send.call_args.args[0])["quotes"])
        self.assertNotIn("TD:BAD", self.w.book.prices)
        self.assertEqual(self.w.book.getq("TD:SPY")["ask"], 120.4)
        self.assertTrue(self.w.book.getq("TD:SPY")["stream"])

    def test_fx_stream(self):
        w = self.w
        ws = Mock()
        tick = dict(PRICE, epoch=int(time.time()))
        ws.recv.side_effect = [json.dumps(dict(msg_type="tick", tick=tick)), b""]
        w.fx_feed.listen(ws, Mock())
        self.assertTrue(w.book.getq("TD:NZD/USD")["stream"])
        self.assertFalse(w.book.ready(global_asset("NZD/USD"), time.time()))
        frames = [json.loads(c.args[0]) for c in ws.send.call_args_list]
        self.assertEqual(len([r for r in frames if "ticks" in r]), 29)
        self.assertTrue(
            all(
                set(r)
                <= {
                    "ticks",
                    "subscribe",
                    "ticks_history",
                    "end",
                    "style",
                    "count",
                    "granularity",
                    "req_id",
                }
                for r in frames
            )
        )
        w.book.s["slip"] = 0
        buy = dict(op="place", key="TD:NZD/USD", kind="Market", qty=10, side="Buy")
        self.assertEqual(w.handle(buy)["price"], 0.6323)
        self.assertEqual(w.handle(dict(buy, side="Sell"))["price"], 0.6321)
        w.fx_feed.disconnect()
        self.assertNotIn(DERIV, w.book.connected)
        with self.assertRaises(Problem):
            w.handle(buy)
        w.book.connected.add(DERIV)
        self.assertTrue(w.book.ready(global_asset("NZD/USD"), time.time()))
        w.ingest({"TD:NZD/USD": tick_price(tick, None)})
        w.ingest({"TD:NZD/USD": None})
        self.assertTrue(w.book.ready(global_asset("NZD/USD"), time.time()))
        self.assertEqual(self.w.book.ready(global_asset("USD/INR"), time.time()), "View only")
        self.assertTrue(self.w.reference_mode(global_asset("USD/INR")))
        with self.assertRaises(Problem):
            self.w.handle(dict(op="place", key="TD:USD/INR", kind="Limit", limit=90, qty=2, side="Buy"))

    def test_no_legacy_fills_or_key_leak(self):
        w = self.w
        w.book.prices["TD:MSFT"] = quote(210, time.time(), source="Twelve Data")
        with self.assertRaises(Problem):
            w.handle(dict(op="place", key="TD:MSFT", kind="Market", qty=1, side="Buy"))
        state = json.dumps(w.handle(dict(op="state", tab="terminal")))
        for secret in (STOCK.identity, STOCK.secret):
            self.assertNotIn(secret, state)


if __name__ == "__main__":
    unittest.main()
