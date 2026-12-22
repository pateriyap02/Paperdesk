"""Exercise launch, renewal, rejected keys and offline recovery without account access."""

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from connections import Connections, ANGEL_NAME
from brokers import ALPACA, Session
from markets import Angel, CredentialsRejected, Problem, angel_seed, otp_code, read_fields
from worker import Worker

SEED = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
FILE = f"API_KEY=mock\nUSER_ID=sample\nPIN=0000\nAngelone API Secret - {SEED}\nAlpaca Key ID=mock-id\nAlpaca Secret Key=mock-token\n"


class AutoConnect(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.w = SimpleNamespace(
            home=Path(self.home.name),
            book=SimpleNamespace(connected=set(), prices={}),
            lock=threading.RLock(),
            error=Mock(),
            angel=Angel(),
        )
        self.auth = Connections(self.w)
        self.auth.path.write_text("placeholder")
        mock_read = patch("markets.subprocess.check_output", return_value=FILE.encode())
        self.render = mock_read.start()
        self.addCleanup(mock_read.stop)
        self.auth.scan()

    def test_rtf_and_totp(self):
        fields = read_fields(self.auth.path)
        self.assertEqual(fields["alpacasecretkey"], "mock-token")
        self.assertEqual(otp_code(angel_seed(fields), 59), "287082")
        self.assertEqual(otp_code("otpauth://totp/Example?secret=" + SEED, 59), "287082")
        with self.assertRaises(CredentialsRejected):
            otp_code("invalid!", 59)

    @patch("connections.Angel.connect", autospec=True)
    def test_login_at_start_and_after_token_expiry(self, login):
        def accept(c, path, otp):
            c.headers = {"Authorization": "example"}

        login.side_effect = accept
        self.assertTrue(self.auth.ensure(ANGEL_NAME))
        self.assertIn(ANGEL_NAME, self.w.book.connected)
        self.assertTrue(self.auth.ensure(ANGEL_NAME))
        self.assertEqual(login.call_count, 1)
        self.w.angel.headers = None
        self.assertFalse(self.auth.ensure(ANGEL_NAME))
        self.auth.last_login = time.time() - 120
        self.assertTrue(self.auth.ensure(ANGEL_NAME))
        self.assertEqual(login.call_count, 2)
        self.auth.login_day = "2000-01-01"
        self.auth.last_login = time.time() - 120
        self.assertTrue(self.auth.ensure(ANGEL_NAME))
        self.assertEqual(login.call_count, 3)
        self.auth.pause(ANGEL_NAME)
        self.assertFalse(self.auth.ensure(ANGEL_NAME))
        self.assertIsNone(self.w.angel.headers)
        self.assertTrue(self.auth.ensure(ANGEL_NAME, True))

    @patch("connections.authenticate")
    def test_key_verification_and_update(self, td):
        td.side_effect = [CredentialsRejected("Rejected"), Session(ALPACA, "mock-id", "corrected-key")]
        self.assertFalse(self.auth.ensure(ALPACA))
        self.assertFalse(self.auth.ensure(ALPACA))
        self.assertEqual(td.call_count, 1)
        self.assertNotIn(ALPACA, self.w.book.connected)
        self.render.return_value = FILE.replace("mock-token", "corrected-key").encode()
        self.auth.path.write_text("changed")
        self.auth.scan()
        self.assertTrue(self.auth.ensure(ALPACA))
        self.assertEqual(self.auth.sessions[ALPACA].secret, "corrected-key")
        self.assertTrue(self.auth.ensure(ALPACA))
        self.assertEqual(td.call_count, 2)
        self.assertIn(ALPACA, self.w.book.connected)
        self.auth.pause(ALPACA)
        self.assertNotIn(ALPACA, self.w.book.connected)
        self.assertNotIn(ALPACA, self.auth.sessions)
        self.assertFalse(self.auth.ensure(ALPACA))

    @patch("connections.Angel.connect", side_effect=CredentialsRejected("Credential error"))
    def test_no_retry_loop_after_rejection(self, login):
        for _ in range(5):
            self.assertFalse(self.auth.ensure(ANGEL_NAME))
        login.assert_called_once()
        self.assertFalse(self.w.book.connected)

    @patch("connections.authenticate")
    def test_network_recovery(self, td):
        td.side_effect = [Problem("Feed unavailable"), Session(ALPACA, "mock-id", "corrected-key")]
        self.assertFalse(self.auth.ensure(ALPACA))
        self.assertFalse(self.auth.ensure(ALPACA))
        self.assertGreater(self.auth.retry[ALPACA], time.time())
        self.auth.retry[ALPACA] = 0
        self.assertTrue(self.auth.ensure(ALPACA))
        self.assertEqual(td.call_count, 2)

    @patch("connections.authenticate")
    def test_pause_wins_over_pending_response(self, td):
        def pause(i, key):
            self.auth.pause(ALPACA)
            return Session(ALPACA, "mock-id", "corrected-key")

        td.side_effect = pause
        self.assertFalse(self.auth.ensure(ALPACA))
        self.assertNotIn(ALPACA, self.w.book.connected)
        self.assertNotIn(ALPACA, self.auth.sessions)

    def test_separate_sessions_and_replacement(self):
        self.assertEqual(set(self.auth.enabled), {ANGEL_NAME, ALPACA})
        with patch("brokers.get", return_value={"SPY": {"latestQuote": {}}}):
            self.assertTrue(self.auth.ensure(ALPACA))
        self.w.book.connected.add("Deriv")
        self.render.return_value = FILE.replace("mock-token", "new-token").encode()
        self.auth.path.write_text("file updated")
        self.auth.scan()
        self.assertEqual(self.w.book.connected, {"Deriv"})
        self.assertNotIn(ALPACA, self.auth.sessions)

    def test_worker_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            w = Worker(ROOT / "resources", Path(temp))
            self.addCleanup(w.book.db.close)
            self.addCleanup(w.lockfile.close)
            self.assertTrue(w.handle(dict(op="disconnect")))
            self.assertTrue(w.handle(dict(op="broker", provider=ALPACA, pause=True)))
            self.assertTrue(w.handle(dict(op="select", key="NSE:RELIANCE-EQ")))
            state = w.handle(dict(op="state", tab="terminal"))
            self.assertEqual(state["config"]["selected"], "NSE:RELIANCE-EQ")
            self.assertEqual(state["feedStatus"][ANGEL_NAME], "Paused until restart")
            self.assertEqual(state["feedStatus"][ALPACA], "Paused until restart")


if __name__ == "__main__":
    unittest.main()
