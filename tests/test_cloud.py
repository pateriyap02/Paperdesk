import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import cloud
from worker import Worker
from markets import Problem


class CloudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.w = Worker(ROOT / "resources", Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.w.book.db.close()
        cls.w.lockfile.close()
        cls.tmp.cleanup()

    def setUp(self):
        self.c = cloud.Cloud(self.w)
        self.c.disconnect()
        cloud.save_json(
            self.c.path.parent / "mac.json",
            dict(installed=dict(client_id=cloud.CLIENT, client_secret="example")),
        )
        self.account = dict(
            client=cloud.CLIENT,
            email="example",
            auth="supabase-token",
            auth_refresh="refresh",
            drive="drive-token",
            drive_refresh="renew",
            auth_until=time.time() + 3600,
            drive_until=time.time() + 3600,
            auto=True,
        )

    def test_backup(self):
        b = self.w.book
        with b.db:
            b.write("credentials", {"token": "local-only-secret"})
            b.write("prices", {"test": "cache-only"})
            b.db.execute("INSERT INTO notes VALUES ('holding:test','test','नोट',1)")
            b.db.execute("""INSERT INTO orders VALUES (2,'Open','{"status":"Open"}')""")
        raw = cloud.backup_bytes(self.w)
        data = gzip.decompress(raw)
        self.assertNotIn(b"local-only-secret", data)
        self.assertNotIn(b"cache-only", data)
        self.c.store(self.account)

        def drive(url, token, body=None, mime=None, binary=False):
            self.assertEqual(token, "drive-token")
            if url.startswith(cloud.UPLOAD):
                self.assertIn(b"appDataFolder", body)
                self.assertNotIn(b"supabase-token", body)
                return dict(size=str(len(raw)), id="ok", sha256Checksum=hashlib.sha256(raw).hexdigest())
            if binary:
                self.assertEqual(url, cloud.DRIVE + "/ok?alt=media")
                return raw
            self.assertIn("spaces=appDataFolder", url)
            return dict(files=[dict(id="ok", name="Paperdesk-test.json.gz")])

        with patch("cloud.request", drive):
            self.c.handle(dict(action="backup"))
            self.c.handle(dict(action="list"))
            with self.assertRaises(Problem):
                self.c.handle(dict(action="recover", id="../wrong"))
            name = self.c.handle(
                dict(action="recover", id="ok", sha256Checksum=hashlib.sha256(raw).hexdigest())
            )["file"]
        db = sqlite3.connect(self.w.root / "recovered" / name)
        self.assertEqual(db.execute("SELECT body FROM notes").fetchone()[0], "नोट")
        self.assertEqual(db.execute("SELECT status FROM orders").fetchone()[0], "Cancelled")
        self.assertEqual(b.db.execute("SELECT status FROM orders").fetchone()[0], "Open")
        self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        db.close()

    def test_fresh_signin_skips_empty_backup_and_restores_once(self):
        with tempfile.TemporaryDirectory() as local, tempfile.TemporaryDirectory() as previous:
            dest = Worker(ROOT / "resources", Path(local))
            src = Worker(ROOT / "resources", Path(previous))
            for worker in (dest, src):
                self.addCleanup(worker.book.db.close)
                self.addCleanup(worker.lockfile.close)
            empty = cloud.backup_bytes(dest)
            src.handle(dict(op="manual", action="add", kind="FD", name="Earlier deposit",
                            start="2020-01-01", maturity="2030-01-01", rate=6,
                            frequency="Quarterly", cost=10000))
            src.book.notes(dict(action="save", id="holding:fd", label="FD", body="Long term"))
            earlier = cloud.backup_bytes(src)
            def drive(url, token, binary=False):
                if binary:
                    return empty if "/empty?" in url else earlier
                return dict(files=[dict(id=k, name="Paperdesk-"+k+".json.gz",
                                        sha256Checksum=hashlib.sha256(raw).hexdigest())
                                   for k, raw in [("empty", empty), ("prior", earlier)]])
            c = dest.cloud
            c.store(self.account)
            with patch("cloud.request", side_effect=drive) as requests:
                c.restore_on_signin("drive-token")
                count = requests.call_count
                c.restore_on_signin("drive-token")
                self.assertEqual(requests.call_count, count)
            self.assertEqual(dest.book.s["manual"], src.book.s["manual"])
            self.assertEqual(dest.book.read("manualEvents"), src.book.read("manualEvents"))
            self.assertEqual(dest.book.notes(dict(action="list")), src.book.notes(dict(action="list")))
            self.assertEqual(dest.book.read("book")["started"], src.book.s["started"])
            c.session["email"] = "another@example.com"
            with patch("cloud.request") as requests:
                c.restore_on_signin("other-token")
                requests.assert_not_called()

    def test_disabled(self):
        with patch("cloud.request", return_value={"external": {"google": False}}):
            with self.assertRaisesRegex(Problem, "disabled"):
                self.c.handle({"action": "login"})
        self.assertFalse(self.c.handle({"action": "status"})["pending"])

    def test_signin(self):
        # Exercise token exchange and state transitions without touching the browser or a local port.
        gate = threading.Event()
        calls = []

        class FakeServer:
            server_address = ("127.0.0.1", 5678)

            def __init__(self, *args):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def handle_request(self):
                gate.wait(2)
                self.code = "test-code"

        def request(url, token=None, body=None, mime=None):
            calls.append((url, token, body))
            return dict(
                external=dict(google=True),
                id_token="identity",
                refresh_token="private",
                scope=cloud.SCOPE,
                access_token="auth-token",
                expires_in=3600,
                app_metadata=dict(provider="google"),
                email="test@example.com",
            )

        with patch("cloud.request", request), patch("cloud.LocalServer", FakeServer):
            url = self.c.handle(dict(action="login"))
            params = parse_qs(urlsplit(url).query)
            self.assertIn(cloud.SCOPE, params["scope"][0])
            self.assertEqual(params["code_challenge_method"], ["S256"])
            self.assertNotIn("code_verifier", params)
            gate.set()
            for _ in range(100):
                status = self.c.handle(dict(action="status"))
                if not status["pending"]:
                    break
                time.sleep(0.01)
            self.assertEqual(status["email"], "test@example.com")
            self.assertNotIn("token", json.dumps(status))
            self.assertEqual(params["access_type"], ["offline"])
            self.assertEqual(parse_qs(calls[1][2].decode())["code"], ["test-code"])
            self.assertEqual(
                hashlib.sha256(calls[2][2]["nonce"].encode()).hexdigest(), params["nonce"][0]
            )
            self.assertEqual(calls[2][2]["id_token"], "identity")
            self.assertEqual(calls[3][1], "auth-token")
            self.assertTrue(cloud.Cloud(self.w).status()["automatic"])
            self.c.handle(dict(action="logout"))
            self.assertFalse(self.c.session)
            self.assertFalse(self.c.path.exists())
            with self.assertRaises(Problem):
                self.c.handle(dict(action="backup"))

    def test_refresh_and_pause(self):
        self.c.store(dict(self.account, auth_until=0, drive_until=0))
        self.assertEqual(self.c.path.stat().st_mode & 0o777, 0o600)
        c = cloud.Cloud(self.w)
        with patch(
            "cloud.request",
            side_effect=[
                dict(access_token="new", refresh_token="rotated", expires_in=3600),
                dict(access_token="second", expires_in=3600),
            ],
        ) as requests:
            self.assertEqual(c.token(), "second")
            self.assertEqual(requests.call_args_list[0].kwargs["body"]["refresh_token"], "refresh")
            self.assertEqual(requests.call_args_list[1].args[0], cloud.GOOGLE)
            self.assertEqual(cloud.Cloud(self.w).session["auth_refresh"], "rotated")
        c.handle({"action": "pause"})
        paused = cloud.Cloud(self.w)
        with patch("cloud.request") as requests:
            paused.sync()
            requests.assert_not_called()
        paused.handle({"action": "resume"})
        self.assertTrue(cloud.Cloud(self.w).status()["automatic"])
        paused.session["drive_until"] = 0
        with patch("cloud.request", side_effect=cloud.Reconnect("Reconnect")):
            paused.sync()
        self.assertFalse(paused.path.exists())
        self.assertEqual(paused.status()["error"], "Reconnect")

    def test_retry_dirty_restart_and_checksum(self):
        c = self.c
        c.store(self.account)
        with patch("cloud.request", side_effect=Problem("Offline")):
            c.sync()
        self.assertTrue(c.retry)
        self.assertIn("Retrying", c.error)
        with patch(
            "cloud.request",
            return_value=dict(id="new", size=len(cloud.backup_bytes(self.w)), sha256Checksum="bad"),
        ):
            c.sync(final=True)
        self.assertIn("verify", c.error)
        self.assertFalse(c.status()["last"])
        with patch.object(c, "upload", return_value="saved") as upload:
            c.sync(final=True)
            self.assertEqual(upload.call_count, 1)
            self.assertTrue(c.status()["last"])
            with self.w.book.db:
                self.w.book.write("prices", {"test": "excluded"})
            c.sync()
            self.assertEqual(upload.call_count, 1)
        restarted = cloud.Cloud(self.w)

        def patch_file(url, token, body, mime, method):
            self.assertEqual(method, "PATCH")
            self.assertIn("/saved?", url)
            with self.w.book.db:
                self.w.book.write("draftId", "new")
            return dict(id="saved", size=str(len(body)), sha256Checksum=hashlib.sha256(body).hexdigest())

        with patch("cloud.request", side_effect=patch_file) as requests:
            restarted.sync()
            restarted.sync()
            restarted.sync()
            self.assertEqual(requests.call_count, 2)
