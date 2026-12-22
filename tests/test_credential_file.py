"""Real macOS RTF round trips, using only generated test values."""

from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from threading import RLock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from brokers import ALPACA, Session
from credential_file import write_credentials, version, LABELS
from connections import Connections
from markets import read_fields, read_credential_text, Problem, CredentialsRejected


class CredentialStorage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.path = self.home / "credentials.rtf"
        self.path.write_bytes(
            subprocess.check_output(
                ["/usr/bin/textutil", "-convert", "rtf", "-format", "txt", "-stdin", "-stdout"],
                input=b"api_key=mock\nuser_id=test\npin=0000\nAngel One API Secret=EXAMPLE\nPersonal note\n",
            )
        )
        self.original = read_fields(self.path)
        self.w = SimpleNamespace(
            home=self.home,
            lock=RLock(),
            book=SimpleNamespace(connected=set(), prices={}),
            error=lambda *args: None,
        )
        self.auth = Connections(self.w)
        self.auth.scan()

    def test_prepare_and_preserve(self):
        write_credentials(self.path, version(self.path))
        fields = read_fields(self.path)
        self.assertEqual(fields, {**self.original, **dict.fromkeys(LABELS, "")})
        self.assertIn("Personal note", read_credential_text(self.path))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        v = version(self.path)
        write_credentials(self.path, v)
        self.assertEqual(v, version(self.path))

    @patch("connections.authenticate")
    def test_verified_alpaca_replacement_and_reload(self, auth):
        auth.side_effect = lambda name, values: Session(name, *values)
        for name, values in [
            (ALPACA, ("paperid", "mock-secret=2")),
            (ALPACA, ("new-paperid", "new-secret")),
        ]:
            self.assertTrue(self.auth.ensure(name, True, values, persist=True))
        self.assertEqual(self.auth.manual, {})
        self.assertEqual(
            read_fields(self.path),
            dict(
                self.original,
                alpacakeyid="new-paperid",
                alpacasecretkey="new-secret",
            ),
        )
        fresh = Connections(self.w)
        fresh.scan()
        self.assertTrue(fresh.ensure(ALPACA))
        self.assertEqual(fresh.sessions[ALPACA].identity, "new-paperid")
        self.assertEqual(list(self.home.iterdir()), [self.path])

    def test_rejection_and_otp_never_write(self):
        before = self.path.read_bytes()
        with patch("connections.authenticate", side_effect=CredentialsRejected("rejected")):
            with self.assertRaises(CredentialsRejected):
                self.auth.ensure(ALPACA, True, ("testid", "bad-key"), persist=True)
        with self.assertRaises(Problem):
            self.auth.ensure("Angel One", True, "123456", persist=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.auth.manual)

    def test_local_edit_wins_and_no_staging_copy(self):
        v = version(self.path)
        original = self.path.read_bytes()
        self.path.write_bytes(original + b"\n")
        with self.assertRaises(Problem):
            write_credentials(self.path, v)
        with patch("credential_file.os.replace", side_effect=OSError()):
            with self.assertRaises(Problem):
                write_credentials(self.path, version(self.path))
        self.assertEqual(list(self.home.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), original + b"\n")

    def test_refuse_symlinks(self):
        target = self.home / "credentials-link.rtf"
        target.symlink_to(self.path)
        with self.assertRaises(Problem):
            write_credentials(target, None)
