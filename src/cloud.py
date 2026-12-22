"""Private Mac login and automatic paper ledger snapshots in Google Drive."""

import os
import stat

import base64
import gzip
import hashlib
import io
import json
import re
import secrets
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from book import Book
from markets import NoRedirect, Problem, DEFAULT
from project import URL, PUBLISHABLE

AUTH = URL + "/auth/v1/"
GOOGLE = "https://oauth2.googleapis.com/token"
CLIENT = "226557765618-0qcqf9lkf2ht9l25s596tfe0mfrfm6c7.apps.googleusercontent.com"
DRIVE = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive.appdata"
LIMIT = 32 * 1024 * 1024
CONFIG = ("book", "saved", "legs", "draftId", "strategyIds", "manualEvents")
TABLES = {
    "config": "k TEXT PRIMARY KEY,v TEXT",
    "orders": "id INTEGER PRIMARY KEY,status TEXT,detail TEXT",
    "fills": "id INTEGER PRIMARY KEY,detail TEXT",
    "marks": "t INTEGER PRIMARY KEY,nav REAL,benchmark REAL",
    "notes": "id TEXT PRIMARY KEY,label TEXT NOT NULL,body TEXT NOT NULL,updated INTEGER NOT NULL",
}


def backup_bytes(w):
    with w.lock:
        data = {}
        for table, schema in TABLES.items():
            fields = ",".join(item.split()[0] for item in schema.split(","))
            rows = w.book.db.execute(f"SELECT {fields} FROM {table} ORDER BY 1")
            data[table] = [list(row) for row in rows if table != "config" or row[0] in CONFIG]
    raw = json.dumps(dict(paperdesk=1, tables=data), allow_nan=False).encode()
    if len(raw) > LIMIT:
        raise Problem("Ledger exceeds 32 MiB. Use a local backup.")
    return gzip.compress(raw, mtime=0)


def snapshot_tables(raw):
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        content = stream.read(LIMIT + 1)
    if len(content) > LIMIT:
        raise Problem("Backup exceeds the size limit.")
    snapshot = json.loads(content)
    tables = snapshot["tables"]
    if snapshot["paperdesk"] != 1 or set(tables) != set(TABLES):
        raise Problem("Incompatible backup.")
    cfg = {k: json.loads(v) for k, v in tables["config"]}
    if not set(cfg).issubset(CONFIG) or not isinstance(cfg["book"]["positions"], dict):
        raise Problem("Invalid ledger settings.")
    return tables


def recover(raw, root):
    return recover_tables(snapshot_tables(raw), root)


def recover_tables(tables, root):
    for row in tables["orders"]:
        order = json.loads(row[2])
        if row[1] == "Open":
            order.update(status="Cancelled", reason="Cancelled on recovery")
            row[1:] = ["Cancelled", json.dumps(order)]
    directory = root / "recovered"
    directory.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=directory, prefix="Paperdesk-", suffix=".sqlite", delete=False
    ) as f:
        path = Path(f.name)
    try:
        db = sqlite3.connect(path)
        try:
            with db:
                for table, schema in TABLES.items():
                    db.execute(f"CREATE TABLE {table} ({schema})")
                    args = ",".join("?" for _ in schema.split(","))
                    db.executemany(f"INSERT INTO {table} VALUES ({args})", tables[table])
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise Problem("Backup failed its integrity check.")
        finally:
            db.close()
        return path.name
    except Exception:
        path.unlink(missing_ok=True)
        raise


class Reconnect(Problem):
    pass


class Missing(Problem):
    pass


def request(url, token=None, body=None, mime="application/json", binary=False, method=None):
    headers = {"Content-Type": mime}
    if url.startswith(AUTH):
        headers["apikey"] = PUBLISHABLE
    if token:
        headers["Authorization"] = "Bearer " + token
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=20) as res:
            data = res.read(LIMIT + 65537)
        if len(data) > LIMIT + 65536:
            raise Problem("Cloud response exceeds size limit.")
        return data if binary else json.loads(data or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 401 or (e.code == 400 and url in (GOOGLE, AUTH + "token?grant_type=refresh_token")):
            raise Reconnect("Access expired. Reconnect with Google to resume backups.") from None
        if e.code == 404:
            raise Missing("Drive backup missing.") from None
        if e.code == 403:
            raise Problem("Access denied. Check Drive API and private app folder consent.") from None
        raise Problem("Cloud request failed (HTTP %d)." % e.code) from None
    except (OSError, ValueError):
        raise Problem("Cloud unavailable. Check the network and try again.") from None


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        params = parse_qs(url.query)
        if (
            self.headers.get("Host") != self.server.host
            or url.path != "/"
            or params.get("state") != [self.server.state]
            or not ("error" in params or "code" in params)
        ):
            self.send_error(404)
            return
        self.server.code = params.get("code", [""])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(b"Return to Paperdesk to check sign-in. You can close this tab.")


class LocalServer(HTTPServer):
    allow_reuse_address = False

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(2)
        return sock, addr

    def handle_error(self, *args):
        pass


def private_json(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "r") as stream:
        st = os.fstat(stream.fileno())
        if st.st_uid != os.getuid() or st.st_mode & 0o077 or not stat.S_ISREG(st.st_mode):
            raise Problem("Check private file permissions in credentials.")
        return json.load(stream)


def save_json(path, obj):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        try:
            json.dump(obj, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


class Cloud:
    def __init__(self, w):
        self.w = w
        self.lock = threading.RLock()
        self.pending = None
        self.error = ""
        self.busy = False
        self.session = None
        self.files = {}
        self.wake = threading.Event()
        self.path = w.home / "credentials" / "session.json"
        self.seen = None
        self.stopping = False
        self.retry = 0
        self.failures = 0
        try:
            s = private_json(self.path)
            if s["client"] != CLIENT or not all(
                s.get(k) for k in ("auth", "auth_refresh", "drive", "drive_refresh", "email")
            ):
                raise ValueError
            self.session = s
        except FileNotFoundError:
            pass
        except Exception:
            self.error = "Could not load the private session. Sign in again."

    def store(self, s):
        try:
            save_json(self.path, s)
        except OSError:
            raise Problem("Cannot save the session. Check credentials folder permissions.") from None
        self.session = s

    def google(self, **params):
        info = private_json(self.path.parent / "mac.json")["installed"]
        if info["client_id"] != CLIENT:
            raise Problem("Unexpected Google desktop client.")
        return request(
            GOOGLE,
            body=urlencode(
                dict(client_id=CLIENT, client_secret=info["client_secret"], **params)
            ).encode(),
            mime="application/x-www-form-urlencoded",
        )

    def start(self):
        if self.pending or self.session:
            raise Problem("Sign-in is already active.")
        if not (self.path.parent / "mac.json").is_file():
            raise Problem("Missing Google desktop configuration. See README.md.")
        if not request(AUTH + "settings").get("external", {}).get("google"):
            raise Problem("Google is disabled in Supabase. Complete Google provider setup in README.md.")
        server = LocalServer(("127.0.0.1", 0), Callback)
        server.host = "127.0.0.1:%d" % server.server_address[1]
        server.state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        nonce = secrets.token_hex(32)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        )
        self.pending = server
        self.error = ""
        threading.Thread(target=self.finish, args=(server, verifier, nonce), daemon=True).start()
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
            dict(
                client_id=CLIENT,
                redirect_uri="http://" + server.host + "/",
                response_type="code",
                scope="openid email profile " + SCOPE,
                code_challenge=challenge,
                code_challenge_method="S256",
                state=server.state,
                nonce=hashlib.sha256(nonce.encode()).hexdigest(),
                access_type="offline",
                prompt="consent select_account",
            )
        )

    def finish(self, server, verifier, nonce):
        session = None
        error = ""
        try:
            server.timeout = 0.4
            server.code = None
            deadline = time.monotonic() + 180
            with server:
                while self.pending is server and time.monotonic() < deadline and server.code is None:
                    server.handle_request()
            if not server.code or self.pending is not server:
                raise Problem("Sign-in cancelled or timed out. Try again.")
            g = self.google(
                grant_type="authorization_code",
                code=server.code,
                code_verifier=verifier,
                redirect_uri="http://" + server.host + "/",
            )
            if SCOPE not in g.get("scope", "").split() or not g.get("refresh_token"):
                raise Problem("Grant private Drive folder access for automatic backup.")
            a = request(
                AUTH + "token?grant_type=id_token",
                body=dict(
                    provider="google",
                    id_token=g["id_token"],
                    access_token=g["access_token"],
                    nonce=nonce,
                ),
            )
            user = request(AUTH + "user", a["access_token"])
            if user.get("app_metadata", {}).get("provider") != "google":
                raise Problem("Google identity check failed.")
            session = dict(
                client=CLIENT,
                email=user["email"],
                auth=a["access_token"],
                auth_refresh=a["refresh_token"],
                auth_until=time.time() + int(a["expires_in"]) - 120,
                drive=g["access_token"],
                drive_refresh=g["refresh_token"],
                drive_until=time.time() + int(g["expires_in"]) - 120,
                auto=True,
            )
        except Problem as e:
            error = str(e)
        except Exception:
            error = "Google sign-in failed. Check the desktop client and try again."
        with self.lock:
            if self.pending is server:
                if session:
                    try:
                        self.store(session)
                    except Problem as e:
                        error = str(e)
                self.error = error
                self.pending = None
                self.reset()

    def reset(self):
        self.seen = None
        self.failures = self.retry = 0
        self.files = {}
        self.wake.set()

    def token(self):
        s = self.session
        if not s:
            raise Problem("Sign in to Google first.")
        if s["auth_until"] <= time.time():
            a = request(
                AUTH + "token?grant_type=refresh_token", body=dict(refresh_token=s["auth_refresh"])
            )
            self.store(
                dict(
                    s,
                    auth=a["access_token"],
                    auth_refresh=a["refresh_token"],
                    auth_until=time.time() + int(a["expires_in"]) - 120,
                )
            )
            s = self.session
        if s["drive_until"] <= time.time():
            g = self.google(grant_type="refresh_token", refresh_token=s["drive_refresh"])
            self.store(
                dict(
                    s,
                    drive=g["access_token"],
                    drive_refresh=g.get("refresh_token", s["drive_refresh"]),
                    drive_until=time.time() + int(g["expires_in"]) - 120,
                )
            )
        return self.session["drive"]

    def status(self):
        # No locks here. A Drive request must never stall the trading screen.
        s = self.session or {}
        return dict(
            email=s.get("email", ""),
            pending=bool(self.pending),
            error=self.error,
            automatic=s.get("auto", False),
            last=s.get("last", 0),
            busy=self.busy,
        )

    def disconnect(self, message=""):
        self.session = self.pending = None
        self.reset()
        self.error = message
        self.path.unlink(missing_ok=True)

    def run(self):
        while not self.stopping:
            self.wake.wait(2)
            self.wake.clear()
            if self.stopping:
                return
            self.sync()

    def local_activity(self):
        b = self.w.book
        return bool(b.s.get("positions") or b.s.get("manual") or b.s.get("manualActivity")
                    or self.w.legs or self.w.saved or b.read("manualEvents")
                    or b.db.execute("SELECT EXISTS(SELECT 1 FROM orders) OR EXISTS(SELECT 1 FROM fills) "
                                    "OR EXISTS(SELECT 1 FROM notes)").fetchone()[0])

    def drive_snapshots(self, token):
        params = dict(spaces="appDataFolder", q="trashed = false and name contains 'Paperdesk-'",
                      fields="nextPageToken,files(id,name,sha256Checksum,modifiedTime)",
                      orderBy="modifiedTime desc", pageSize=100)
        while True:
            page = request(DRIVE + "?" + urlencode(params), token)
            for row in page["files"]:
                if (re.fullmatch(r"[\w-]+", row["id"]) and row["name"].startswith("Paperdesk-")
                        and row["name"].endswith(".json.gz")):
                    yield row
            if not page.get("nextPageToken"):
                return
            params["pageToken"] = page["nextPageToken"]

    def restore_on_signin(self, token):
        w, b = self.w, self.w.book
        account = self.session["email"].casefold()
        with w.lock:
            if b.read("driveRestoreAccount") == account:
                return
            # A portfolio with user-entered records is already in use.
            if self.local_activity():
                with b.db:
                    b.write("driveRestoreAccount", account)
                return
        for item in self.drive_snapshots(token):
            raw = request(DRIVE + "/" + item["id"] + "?alt=media", token, binary=True)
            if hashlib.sha256(raw).hexdigest() != item["sha256Checksum"]:
                raise Problem("Drive restore checksum mismatch.")
            tables = snapshot_tables(raw)
            cfg = {k: json.loads(v) for k, v in tables["config"]}
            # A closed portfolio still has a history. Respect its latest state.
            if not (tables["orders"] or tables["fills"] or cfg.get("manualEvents")
                    or cfg["book"].get("positions") or cfg["book"].get("manual")
                    or cfg["book"].get("manualActivity")):
                continue
            with tempfile.TemporaryDirectory(dir=w.root) as tmp:
                folder = Path(tmp)
                name = recover_tables(tables, folder)
                candidate = Book(folder / "recovered" / name, b.cat, b.refs)
                try:
                    candidate.values(time.time())
                    with w.lock:
                        if not self.local_activity():
                            self.install_snapshot(candidate, account)
                finally:
                    candidate.db.close()
            break
        with w.lock, b.db:
            b.write("driveRestoreAccount", account)

    def install_snapshot(self, candidate, account):
        w, b = self.w, self.w.book
        # Preserve a local recovery copy, including any customized watchlists/settings.
        recover(backup_bytes(w), w.root)
        state = candidate.s
        if state["selected"] not in b.cat and not state["selected"].startswith("TD:"):
            state["selected"] = DEFAULT
        saved = candidate.read("saved") or {}
        legs = candidate.read("legs") or []
        draft = candidate.read("draftId") or w.draft_id
        ids = candidate.read("strategyIds") or {}
        with b.db:
            for table in TABLES:
                if table == "config":
                    b.db.executemany("DELETE FROM config WHERE k=?", [(k,) for k in CONFIG])
                    for k in CONFIG:
                        value = candidate.read(k)
                        if value is not None:
                            b.write(k, value)
                else:
                    b.db.execute("DELETE FROM " + table)
                    slots = ",".join("?" for _ in TABLES[table].split(","))
                    b.db.executemany(f"INSERT INTO {table} VALUES ({slots})",
                                     candidate.db.execute("SELECT * FROM " + table))
            b.write("book", state)
            b.write("driveRestoreAccount", account)
            b.write("driveRestoreTime", int(time.time()))
        b.s, b.pending = state, {}
        w.saved, w.legs, w.draft_id, w.strategy_ids = saved, legs, draft, ids
        w.risk_cache.clear()
        w.publish(b.keys())
        w.ledger_revision = w.revision

    def sync(self, final=False):
        with self.lock:
            if (
                not self.session
                or not self.session["auto"]
                or (not final and time.monotonic() < self.retry)
            ):
                return
            try:
                token = self.token()
                self.restore_on_signin(token)
                with self.w.lock:
                    revision = self.w.book.db.total_changes
                if self.seen == revision:
                    return
                self.busy = True
                payload = backup_bytes(self.w)
                digest = hashlib.sha256(payload).hexdigest()
                s = self.session
                # On every launch, refresh the rolling file even if unchanged since quit.
                if self.seen is None or s.get("digest") != digest:
                    file_id = self.upload(token, payload, s.get("rolling"), True)
                    self.store(dict(s, rolling=file_id, digest=digest, last=int(time.time())))
                self.seen = revision
                self.failures = self.retry = 0
                self.error = ""
            except Reconnect as e:
                self.disconnect(str(e))
            except Exception as e:
                self.failures = min(6, self.failures + 1)
                self.retry = time.monotonic() + min(300, 5 * 2 ** (self.failures - 1))
                self.error = (
                    str(e) if isinstance(e, Problem) else "Could not back up."
                ) + " Retrying automatically."
            finally:
                self.busy = False

    def upload(self, token, payload, file_id=None, auto=False):
        saved = None
        fields = "&fields=id,size,sha256Checksum"
        if file_id and re.fullmatch(r"[\w-]+", file_id):
            try:
                saved = request(
                    UPLOAD + "/" + file_id + "?uploadType=media" + fields,
                    token,
                    payload,
                    "application/gzip",
                    method="PATCH",
                )
            except Missing:
                pass
        if saved is None:
            name = time.strftime("Paperdesk-%Y%m%d-%H%M%SZ.json.gz", time.gmtime())
            if auto:
                name = "Paperdesk-Auto-" + secrets.token_hex(6) + ".json.gz"
            meta = json.dumps(dict(name=name, parents=["appDataFolder"])).encode()
            boundary = secrets.token_hex(24)
            sep = b"--" + boundary.encode()
            body = (
                sep
                + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                + meta
                + b"\r\n"
                + sep
                + b"\r\nContent-Type: application/gzip\r\n\r\n"
                + payload
                + b"\r\n"
                + sep
                + b"--\r\n"
            )
            saved = request(
                UPLOAD + "?uploadType=multipart" + fields,
                token,
                body,
                "multipart/related; boundary=" + boundary,
            )
        if (
            not re.fullmatch(r"[\w-]+", saved.get("id", ""))
            or int(saved["size"]) != len(payload)
            or saved.get("sha256Checksum") != hashlib.sha256(payload).hexdigest()
        ):
            raise Problem("Could not verify the uploaded backup.")
        return saved["id"]

    def handle(self, r):
        action = r["action"]
        if action == "status":
            return self.status()
        with self.lock:
            if action == "login":
                return self.start()
            if action == "logout":
                old = self.session
                self.disconnect()
                if old:
                    try:
                        request(AUTH + "logout?scope=local", old["auth"], {})
                    except Problem:
                        raise Problem("Signed out locally. Could not confirm Supabase logout.") from None
                return {}
            if self.session and action in ("pause", "resume"):
                self.store(dict(self.session, auto=action == "resume"))
                self.error = ""
                self.reset()
                return {}
            try:
                token = self.token()
                if action == "backup":
                    self.upload(token, backup_bytes(self.w))
                    return dict(saved=True)
                if action == "list":
                    params = urlencode(
                        dict(
                            spaces="appDataFolder",
                            q="trashed = false and name contains 'Paperdesk-'",
                            fields="files(id,name,createdTime,modifiedTime,size)",
                            orderBy="modifiedTime desc",
                            pageSize=20,
                        )
                    )
                    rows = request(DRIVE + "?" + params, token).get("files", [])
                    self.files = {
                        x["id"]: x
                        for x in rows
                        if re.fullmatch(r"[\w-]+", x["id"]) and x["name"].endswith(".json.gz")
                    }
                    return list(self.files.values())
                if action == "recover" and r["id"] in self.files:
                    raw = request(DRIVE + "/" + r["id"] + "?alt=media", token, binary=True)
                    try:
                        return dict(file=recover(raw, self.w.root))
                    except Exception:
                        raise Problem("Invalid backup. Your current book is unchanged.") from None
                raise Problem("Refresh the list and retry.")
            except Reconnect as e:
                self.disconnect(str(e))
                raise
