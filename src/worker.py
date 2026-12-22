"""Private line-oriented IPC over the Mac application's pipes. OAuth uses a temporary loopback callback."""

import concurrent.futures
import csv
import fcntl
import gzip
import io
import json
import manual
import os
import re
import sys
import threading
import uuid
import time
from brokers import FIELDS, snapshots, candles
from fx_feed import FxFeed
from derivatives import hedge_keys, holding_models
from cloud import Cloud
from pathlib import Path
from datetime import timedelta
from markets import (
    get,
    current,
    datekey,
    Problem,
    load_catalog,
    global_asset,
    references,
    Angel,
    coin_quote,
    coin_bars,
    kraken_bars,
    KRAKEN_FX,
    ALPACA,
    DERIV,
    FX_REFERENCE,
    public_reference,
    pos,
    COINS,
    MASTER,
    FX,
    BENCH,
    WATCH,
    US,
    WORLD_FUTURES,
    PAIRS,
)
from connections import Connections, ANGEL_NAME
from markets import CredentialsRejected
from book import Book
from streaming import stream
from risk import closes, model
from derivatives import change_basket, chain_state, group_index, fo_snapshot


class Worker:
    def __init__(self, assets, home):
        self.assets = assets
        self.home = home
        self.root = home / "data"
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.lockfile = open(self.root / "session.lock", "a")
        try:
            fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Problem("Paperdesk is already running.")
        self.lock = threading.RLock()
        self.ticks = threading.Condition(self.lock)
        self.revision = self.ledger_revision = self.view = 0
        self.changed = {}
        self.errors = {}
        self.streams = {}
        self.fx_feed = FxFeed(self)
        self.risk_cache = {}
        self.risk_queue = []
        self.risk_busy = False
        self.risk_inflight = None
        self.refreshing = False
        self.angel = Angel()
        self.bars = {}
        self.public_prices = {}
        self.lastChart = 0
        self.cacheRoot = (
            self.root
            if all((self.root / f).exists() for f in ("angel.json.gz", "coins.json.gz"))
            else assets
        )
        try:
            cat = load_catalog(self.cacheRoot)
        except Exception:
            cat = load_catalog(assets)
        self.refFile = self.root / "close.csv.gz"
        if not self.refFile.exists():
            self.refFile = assets / "close.csv.gz"
        refs = references(gzip.decompress(self.refFile.read_bytes()))
        self.build_index(cat)
        self.chainKeys = []
        self.chainUntil = 0
        for path in [self.root / "fo.zip", assets / "fo.zip"]:
            if not path.exists():
                continue
            try:
                snapshot = fo_snapshot(path.read_bytes(), cat)
                if snapshot:
                    refs.update(snapshot)
                    break
            except Exception:
                continue
        self.book = Book(self.root / "ledger.sqlite", cat, refs)
        self.cloud = Cloud(self)
        self.saved = self.book.read("saved") or {}
        self.legs = self.book.read("legs") or []
        self.draft_id = self.book.read("draftId") or "strategy:" + uuid.uuid4().hex
        self.strategy_ids = self.book.read("strategyIds") or {}
        for name in self.saved:
            self.strategy_ids.setdefault(name, "strategy:" + uuid.uuid4().hex)
        with self.book.db:
            self.book.write("draftId", self.draft_id)
            self.book.write("strategyIds", self.strategy_ids)
        self.hasCredentials = (self.home / "credentials.rtf").exists()
        self.connections = Connections(self)
        for k in list(self.book.prices):
            self.book.prices[k]["seen"] = 0
        if self.book.s["selected"] not in cat and not self.book.s["selected"].startswith("TD:"):
            self.book.s["selected"] = WATCH[0]

    def build_index(self, cat):
        self.idx = group_index(cat)
        self.optionCount = sum(i["form"] == "Option" for i in cat.values())
        self.futureCount = sum(i["form"] == "Future" for i in cat.values())

    def refresh_fo(self):
        latest = max((q["ts"] for k, q in self.book.refs.items() if k.startswith("NFO:")), default=0)
        for n in range(8):
            dt = current() - timedelta(days=n)
            if dt.weekday() > 4 or n == 0 and dt.hour < 17:
                continue
            if datekey(latest) >= dt.date().isoformat():
                break
            try:
                raw = get(
                    "https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_"
                    + dt.strftime("%Y%m%d")
                    + "_F_0000.csv.zip",
                    raw=True,
                    timeout=30,
                )
                refs = fo_snapshot(raw, self.book.cat)
                if len(refs) < 1000:
                    continue
                with self.lock:
                    self.book.refs = {
                        k: q for k, q in self.book.refs.items() if not k.startswith("NFO:")
                    }
                    self.book.refs.update(refs)
                    tmp = self.root / "fo.tmp"
                    tmp.write_bytes(raw)
                    tmp.replace(self.root / "fo.zip")
                return
            except Exception:
                continue

    def thread(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def start(self):
        self.thread(self.cloud.run)
        for source in ("Coinbase", "Kraken", "Angel One", ALPACA):
            self.thread(stream, self, source)
        self.thread(self.fx_feed.run)
        for name in FIELDS:
            self.thread(self.run_broker, name)
        for fn in (
            self.connections.watch,
            self.refresh,
            self.run_angel,
            self.run_coins,
            self.run_reference,
            self.run_fx,
            self.timer,
        ):
            self.thread(fn)

    def error(self, src, e=None):
        with self.lock:
            if not e:
                self.errors.pop(src, None)
            else:
                self.errors[src] = str(e) if isinstance(e, Problem) else "Data could not be refreshed."

    def refresh(self, force=False):
        with self.lock:
            if self.refreshing:
                return
            self.refreshing = True
        try:
            if force or datekey((self.cacheRoot / "angel.json.gz").stat().st_mtime) != datekey():
                for name, url in [("angel.json.gz", MASTER), ("coins.json.gz", COINS)]:
                    raw = get(url, raw=True, timeout=50)
                    payload = json.loads(raw)
                    if not isinstance(payload, list) or len(payload) < 100:
                        raise Problem("Incomplete symbol list.")
                    del payload
                    temp = self.root / (name + ".tmp")
                    temp.write_bytes(gzip.compress(raw, compresslevel=2))
                    temp.replace(self.root / name)
                fresh = load_catalog(self.root)
                with self.lock:
                    if BENCH in fresh and WATCH[0] in fresh:
                        self.book.cat = fresh
                        self.build_index(fresh)
                        self.book.preset_lists()
                        if (
                            self.book.s["selected"] not in fresh
                            and not self.book.s["selected"].startswith("TD:")
                            and self.book.s["selected"] not in self.book.s["positions"]
                        ):
                            self.book.s["selected"] = WATCH[0]
                        self.cacheRoot = self.root
                self.error("Catalogue")
        except Exception as e:
            self.error("Catalogue", e)
        finally:
            self.refreshing = False
        self.thread(self.refresh_fo)
        last = max((q["ts"] for k, q in self.book.refs.items() if k.startswith("NSE:")), default=0)
        for n in range(8):
            d = current() - timedelta(days=n)
            if d.weekday() > 4 or n == 0 and d.hour < 17:
                continue
            if datekey(last) >= d.date().isoformat():
                break
            try:
                raw = get(
                    "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_"
                    + d.strftime("%d%m%Y")
                    + ".csv",
                    raw=True,
                    timeout=12,
                )
                refs = references(raw)
                if len(refs) < 100:
                    continue
                with self.lock:
                    self.book.refs.update(refs)
                    tmp = self.root / "close.tmp"
                    tmp.write_bytes(gzip.compress(raw))
                    tmp.replace(self.root / "close.csv.gz")
                break
            except Exception:
                continue

    def timer(self):
        day = datekey()
        checkedClose = None
        while True:
            try:
                with self.lock:
                    self.book.tick(time.time())
                if current().hour >= 18 and checkedClose != datekey():
                    self.thread(self.refresh)
                    checkedClose = datekey()
                if day != datekey():
                    day = datekey()
                    self.thread(self.refresh, True)
            except Exception as e:
                self.error("Ledger", e)
            time.sleep(1)

    def run_fx(self):
        while True:
            try:
                obj = get(FX)
                if not pos(obj["rate"]) or obj["base"] != "USD" or obj["quote"] != "INR":
                    raise Problem("No USD/INR reference.")
                time.strptime(obj["date"], "%Y-%m-%d")
                with self.lock:
                    self.book.fx = dict(rate=float(obj["rate"]), date=obj["date"])
                    with self.book.db:
                        self.book.write("fx", self.book.fx)
                self.error("Frankfurter")
                time.sleep(3600)
            except Exception as e:
                self.error("Frankfurter", e)
                time.sleep(30)

    def hedges(self):
        return [
            key for x in self.book.s["positions"].values() for key in hedge_keys(self, x["instrument"])
        ]

    def items(self, src):
        with self.lock:
            out = []
            for k in dict.fromkeys(self.book.keys() + self.hedges() + [leg["key"] for leg in self.legs]):
                try:
                    i = self.book.info(k)
                except Problem:
                    continue
                if i["src"] == "Angel One" and k not in self.book.cat:
                    continue
                if i["src"] == src and (not i.get("expiry") or i["expiry"] >= datekey()):
                    out.append(i)
            return out

    def publish(self, keys):
        # One revision per batch. A slow view gets only the newest value per symbol.
        self.revision += 1
        for k in keys:
            self.changed[k] = self.revision
        self.ticks.notify()

    def ingest(self, quotes, received=None):
        received = received or time.time()
        with self.lock:
            now = time.time()
            updated = set()
            for k, q in quotes.items():
                old = self.book.prices.get(k, {})
                if q is None:
                    # An explicitly unavailable or non-tradeable quote invalidates the prior spread.
                    if old and old.get("seen") and old.get("source") in (*FIELDS, DERIV):
                        self.book.prices[k] = dict(old, seen=0, reference=True, stream=False)
                        updated.add(k)
                    continue
                if q.get("millis", q["ts"] * 1000) > (now + 5) * 1000:
                    continue
                if (
                    old.get("seen")
                    and old.get("stream")
                    and not q.get("stream")
                    and q["ts"] <= old["ts"]
                ):
                    # Slow snapshots can supply daily stats without replacing a newer IEX spread.
                    if (
                        q.get("source") == ALPACA
                        and old.get("source") == ALPACA
                        and datekey(q["ts"]) == datekey(old["ts"])
                    ):
                        fields = {
                            f: q[f] for f in ("prev", "high", "low", "volume") if q.get(f) is not None
                        }
                        self.book.prices[k] = dict(old, **fields)
                    continue
                if (not old.get("seen") and q["ts"] >= old.get("ts", 0)) or (
                    (q.get("millis", q["ts"] * 1000), q.get("subMillis", 0))
                    >= (old.get("millis", old.get("ts", 0) * 1000), old.get("subMillis", 0))
                ):
                    if (
                        q.get("stream")
                        and q.get("source") == ALPACA
                        and old.get("source") == ALPACA
                        and datekey(old.get("ts", 0)) == datekey(q["ts"])
                    ):
                        for field in ("prev", "high", "low", "volume"):
                            if q.get(field) is None and old.get(field) is not None:
                                q[field] = old[field]
                    q["receivedMs"] = int(received * 1000)
                    self.book.prices[k] = q
                    updated.add(k)
            if updated:
                for key in self.book.keys():
                    if key.startswith("TD:") and self.book.bridge(self.book.info(key)) in updated:
                        updated.add(key)
                self.publish(updated)
            pending = self.book.pending
            if now - self.book.lastsave >= 30 or any(o["key"] in updated for o in pending.values()):
                count = len(pending)
                self.book.tick(now)
                if len(pending) != count:
                    self.ledger_revision = self.revision

    def live(self, after, tab, view):
        with self.ticks:
            b = self.book
            keys = b.keys() if tab == "terminal" else list(b.s["positions"])
            chain = self.chainKeys + [leg["key"] for leg in self.legs] if tab == "chain" else []
            interested = set(keys + chain)
            self.ticks.wait_for(
                lambda: (
                    self.view != view
                    or self.ledger_revision > after
                    or any(self.changed.get(k, 0) > after for k in interested)
                ),
                timeout=0.9,
            )
            if view != self.view:
                return {}
            now = time.time()
            changed = [k for k in keys if self.changed.get(k, 0) > after]
            out = dict(
                now=int(now),
                revision=self.revision,
                items=self.market_items(changed, now),
                connected=list(b.connected),
                resync=self.ledger_revision > after
                or any(self.changed.get(k, 0) > after for k in chain),
            )
            if any(k in b.s["positions"] for k in changed):
                out["account"] = b.values(now)
            return out

    def recent_stream(self, k, seconds):
        q = self.book.prices.get(k, {})
        return q.get("stream") and time.time() - q["seen"] < seconds

    def run_angel(self):
        cursor = 0
        while True:
            if not self.connections.ensure(ANGEL_NAME):
                time.sleep(0.5)
                continue
            session = self.angel.headers
            try:
                items = self.items("Angel One")
                # Reserve space for orders, positions and active basket each turn.
                with self.lock:
                    important = [leg["key"] for leg in self.legs] + [self.book.s["selected"], BENCH]
                    chain = self.chainKeys if time.time() < self.chainUntil else []
                    important += chain[:2]
                    priority = list(dict.fromkeys(important + [i["id"] for i in items]))
                    all_ids = list(dict.fromkeys([i["id"] for i in items] + chain))
                    missing = {k for k in all_ids if k in self.book.cat and not self.recent_stream(k, 5)}
                    priority = [k for k in priority if k in missing][:20]
                    rotate = [k for k in all_ids if k in missing and k not in priority]
                    idx = cursor % max(1, len(rotate))
                    batch = [
                        self.book.cat[k]
                        for k in priority + (rotate[idx:] + rotate[:idx])[: 50 - len(priority)]
                    ]
                    cursor = (idx + 50 - len(priority)) % max(1, len(rotate))
                if not batch:
                    time.sleep(0.35)
                    continue
                qs = self.angel.quotes(batch)
                if session is self.angel.headers:
                    self.ingest(qs)
                    self.error("Angel One")
            except Exception as e:
                self.error("Angel One", e)
                time.sleep(4)
            time.sleep(1.05)

    def run_coins(self):
        stats = {}
        last = {}
        while True:
            items = self.items("Coinbase")
            for i in items:
                k = i["id"]
                if self.recent_stream(k, 8):
                    continue
                try:
                    if time.time() - last.get(k, 0) > 90:
                        try:
                            stats[k] = get(COINS + "/" + k[5:] + "/stats", timeout=5)
                        except Exception:
                            pass
                        last[k] = time.time()
                    self.ingest({k: coin_quote(i, stats.get(k, {}))})
                    self.error("Coinbase")
                except Exception as e:
                    self.error("Coinbase", e)
                time.sleep(0.22)
            time.sleep(1.5)

    def run_broker(self, name):
        cursor = 0
        last_summary = {}
        while True:
            if not self.connections.ensure(name):
                time.sleep(0.5)
                continue
            session = self.connections.sessions.get(name)
            if not session:
                continue
            now = time.monotonic()
            items = [
                i
                for i in self.items(name)
                if session.supports(i)
                and (
                    not self.recent_stream(i["id"], 8)
                    or (name == ALPACA and now - last_summary.get(i["id"], -120) > 60)
                )
            ]
            if not items:
                time.sleep(0.5)
                continue
            cursor %= len(items)
            batch = (items[cursor:] + items[:cursor])[:80]
            cursor += len(batch)
            try:
                data = snapshots(session, batch)
                with self.lock:
                    if session is self.connections.sessions.get(name):
                        for i in batch:
                            last_summary[i["id"]] = now
                        self.ingest(data)
                        self.error(name)
                time.sleep(2)
            except Exception as exc:
                with self.lock:
                    if session is self.connections.sessions.get(name):
                        if isinstance(exc, CredentialsRejected):
                            self.connections.failed(name, exc)
                        else:
                            self.error(name, exc)
                time.sleep(5)

    def reference_mode(self, i):
        name = i["src"]
        if name == FX_REFERENCE:
            return True
        if name not in FIELDS or name in self.connections.paused:
            return False
        session = self.connections.sessions.get(name)
        return not session or not session.supports(i)

    def run_reference(self):
        due = {}
        while True:
            for name in (*FIELDS, FX_REFERENCE):
                for i in self.items(name):
                    k = i["id"]
                    if not self.reference_mode(i) or time.time() < due.get(k, 0):
                        continue
                    due[k] = time.time() + 30
                    try:
                        q = public_reference(i)
                        with self.lock:
                            if self.reference_mode(i):
                                self.public_prices[k] = q
                                self.publish([k])
                    except Exception:
                        due[k] = time.time() + 120
                    time.sleep(0.9)
            time.sleep(1)

    def chart(self, k, sec):
        if sec not in (60, 300, 900, 3600, 86400):
            raise Problem("Invalid interval.")
        with self.lock:
            i = self.book.info(k)
            src = i["src"]
            reference = self.reference_mode(i)
            session = self.connections.sessions.get(src)
            cache_key = (k, sec, reference)
            if cache_key in self.bars and time.time() - self.bars[cache_key][0] < min(sec, 180):
                return self.bars[cache_key][1]
            if not reference and src not in self.book.connected:
                raise Problem("Connect " + src + " to view candles.")
            if time.time() - self.lastChart < 0.4:
                raise Problem("Wait a moment and retry.")
            self.lastChart = time.time()
        if reference:
            rows = public_reference(i, sec)
        elif src == "Coinbase":
            rows = coin_bars(i, sec)
        elif src == DERIV:
            rows = self.fx_feed.bars(i, sec)
        elif src == "Kraken":
            rows = kraken_bars(i, sec)
        elif src == "Angel One":
            rows = self.angel.bars(i, sec)
        else:
            if not session:
                raise Problem("Broker disconnected.")
            rows = candles(session, i, sec)
            if session is not self.connections.sessions.get(src):
                raise Problem("Broker session changed.")
        if not rows:
            raise Problem("No candles for this instrument and interval.")
        with self.lock:
            if len(self.bars) > 50:
                self.bars.pop(next(iter(self.bars)))
            self.bars[cache_key] = (time.time(), rows)
        return rows

    def load_risk(self):
        while True:
            with self.lock:
                if not self.risk_queue:
                    self.risk_busy = False
                    return
                k = self.risk_queue.pop(0)
                self.risk_inflight = k
                day = datekey()
            try:
                i = self.book.info(k)
                time.sleep(max(0, self.lastChart + 0.45 - time.time()))
                rows = self.chart(k, 86400)
                data = closes(rows, time.time(), i["ex"])
                error = ""
            except Exception as e:
                data = {}
                error = str(e) if isinstance(e, Problem) else "Daily bars unavailable"
            with self.lock:
                self.risk_cache[k] = (day, data, error)
                self.risk_inflight = None
            time.sleep(0.68)

    def risk_view(self, out, watch):
        b = self.book
        positions = (
            {k: 1 for k in b.s["watch"]}
            if watch
            else {r["key"]: r["value"] for r in out["account"]["rows"] if not r.get("manual")}
        )
        if not positions:
            if not watch and b.s.get("manual"):
                return dict(
                    note="Manual holdings have no market history. Choose History for recorded account returns or use Scenario."
                )
            return dict(note="No instruments in this selection.")
        today = datekey()
        histories = {}
        problems = {}
        queue = []
        for k in positions:
            i = out["items"].get(k)
            if not i or i["src"] not in b.connected or i.get("publicView"):
                problems[k] = "Connect feed"
            elif self.risk_cache.get(k, (None,))[0] != today:
                queue.append(k)
            else:
                _, histories[k], err = self.risk_cache[k]
                if err:
                    problems[k] = err
        self.risk_queue = [k for k in queue if k != self.risk_inflight]
        if queue:
            if not self.risk_busy:
                self.risk_busy = True
                self.thread(self.load_risk)
            return dict(
                note=f"Loading daily closes · {len(positions) - len(queue)} / {len(positions)}",
                loading=True,
            )
        if problems:
            return dict(note="History is unavailable for part of the selection.", problems=problems)
        return model(positions, histories)

    def search(self, text, group):
        tokens = text.strip().upper().split()[:6]
        exact = "".join(tokens)
        preferred = (
            WATCH
            + ["WORLD:" + s for s in WORLD_FUTURES]
            + ["KFX:" + s for s in KRAKEN_FX]
            + ["TD:" + s for s in PAIRS + US]
            + ["COIN:XRP-USD"]
        )
        cat = self.book.cat
        result = []
        day = datekey()
        for k, i in cat.items():
            if group != "All" and group not in (i["asset"], i["ex"]):
                continue
            if i.get("expiry") and i["expiry"] < day:
                continue
            sym = i["sym"].upper()
            if tokens:
                blob = (
                    sym
                    + " "
                    + i["name"].upper()
                    + " "
                    + i["ex"]
                    + " "
                    + i["src"].upper()
                    + " "
                    + i["form"].upper()
                    + " "
                    + (i.get("expiry") or "")
                )
                if i["asset"] == "FX" or i["ex"] == "METAL":
                    blob += " " + sym.replace("/", "")
                if not all(x in blob for x in tokens):
                    continue
            rank = (
                0
                if exact
                and (exact == sym or i["asset"] in ("FX", "Commodity") and exact == sym.replace("/", ""))
                else 1
                if k in preferred
                else 2
                if sym.startswith(exact)
                else 3,
                preferred.index(k) if k in preferred else 100,
                i["form"] == "Option",
                i.get("expiry", ""),
                len(sym),
                sym,
            )
            result.append((rank, k))
            if len(result) > 300 and not tokens:
                break
        if tokens and group in ("US", "FX", "Commodity", "All"):
            for j, sym in enumerate(US + PAIRS):
                if all(t in sym.replace("/", "") for t in tokens) and group in (
                    "All",
                    cat["TD:" + sym]["asset"],
                ):
                    result.append(((1, j, False, "", 0, ""), "TD:" + sym))
        if not tokens:
            result.extend(
                ((0, j, False, "", 0, ""), k)
                for j, k in enumerate(preferred)
                if k in cat and group in ("All", cat[k]["asset"], cat[k]["ex"])
            )
        ids = list(dict.fromkeys(k for _, k in sorted(result)))[:80]
        rows = [cat[k] for k in ids]
        if (
            group in ("US", "All")
            and exact not in US
            and exact not in {s.replace("/", "") for s in PAIRS}
            and re.fullmatch(r"[A-Z]{1,6}(?:\.[A-Z])?", exact)
        ):
            rows.insert(0 if group == "US" else min(5, len(rows)), global_asset(exact))
        return rows

    def market_items(self, keys, now):
        b = self.book
        items = {}
        for k in keys:
            try:
                i = b.info(k)
            except Problem:
                continue
            q = b.getq(k)
            reference = self.reference_mode(i)
            if reference and k in self.public_prices:
                q = self.public_prices[k]
            reason = b.ready(i, now)
            if reference and i["src"] in b.connected:
                reason = "View only"
            items[k] = dict(**i, inrRate=b.rate(i), quote=q, reason=reason, publicView=reference)
        return items

    def state(self, tab):
        b = self.book
        now = time.time()
        s = b.s
        out = dict(
            now=int(now),
            revision=self.revision,
            view=self.view,
            config={k: v for k, v in s.items() if k != "positions"},
            items=self.market_items(b.keys(), now),
            account=b.values(now),
            models=holding_models(self, now),
            basketCount=len(self.legs),
            noted=[row[0] for row in b.db.execute("SELECT id FROM notes")],
            pending=list(b.pending.values()),
            fills=b.history("fills", "limit 250"),
            orders=b.history("orders", "limit 250"),
            connected=list(b.connected),
            problems=dict(self.errors),
            streams={name: dict(status) for name, status in self.streams.items()},
            fx=b.fx,
            credentials=self.hasCredentials,
            cloud=self.cloud.status(),
            feedStatus=dict(self.connections.status),
            autoConnect=dict(self.connections.enabled),
            instruments=len(b.cat),
            refreshing=self.refreshing,
            updated=datekey((self.cacheRoot / "angel.json.gz").stat().st_mtime),
        )
        # History rows need the current underlying even after leaving the watchlist.
        out["symbolRoots"] = {
            r["key"]: b.cat[r["key"]]["root"]
            for r in out["orders"] + out["fills"]
            if b.cat.get(r["key"], {}).get("root")
        }
        if tab == "activity":
            out["manualEvents"] = (b.read("manualEvents") or [])[-250:][::-1]
        if tab in ("portfolio", "analytics"):
            out.update(b.report(now))
        return out

    def export(self, table):
        if table == "chain":
            rows = []
            chain = chain_state(self, self.exportSelection, time.time())
            for row in chain["rows"]:
                for cp in ("CE", "PE"):
                    if row.get(cp):
                        i = row[cp]
                        q = i["q"]
                        rows.append(
                            dict(
                                symbol=i["sym"],
                                exchange=chain["exchange"],
                                expiry=chain["expiry"],
                                strike=row["k"],
                                side=cp,
                                lot=i["mult"],
                                IST=current(q["ts"]).isoformat() if q else None,
                                **q,
                                **(i.get("greeks") or {}),
                            )
                        )
        elif table == "manual":
            rows = [
                dict(r, time=current(r["time"]).isoformat())
                for r in reversed(self.book.read("manualEvents") or [])
            ]
        elif table == "holdings":
            rows = [
                dict(
                    name=r["sym"],
                    category=r["asset"],
                    instrument=r["form"],
                    units=r["qty"],
                    costINR=r["avg"],
                    valuePerUnitINR=r["price"],
                    totalINR=r["value"],
                    openPnLINR=r["pnl"],
                    incomeINR=a["income"],
                    start=a["start"],
                    maturity=a.get("maturity"),
                    annualRate=a.get("rate"),
                    frequency=a.get("frequency"),
                    faceINR=a.get("face"),
                    projectionINR=r["maturityValue"],
                    priceOrTermsIST=current(r["ts"]).isoformat(),
                    updatedIST=current(a["updated"]).isoformat(),
                )
                for r in manual.holdings(self.book, time.time())
                for a in [self.book.s["manual"][r["key"]]]
            ]
        elif table == "marks":
            rows = [
                dict(IST=current(t).isoformat(), NAV=nav, NIFTY50=v)
                for t, nav, v in self.book.db.execute("select * from marks order by t")
            ]
        elif table == "report":
            stats = self.book.report(time.time())["stats"]
            rows = [dict(metric=k, value=v) for k, v in stats.items() if not isinstance(v, list)]
            rows.extend(
                dict(metric=k, value=v) for k, v in self.book.values(time.time()).items() if k != "rows"
            )
        else:
            rows = self.book.history(table)
            for r in rows:
                for k in ("time", "quoteTime", "filled"):
                    if r.get(k):
                        r[k] = current(r[k]).isoformat()
        if not rows:
            raise Problem("No records to export yet.")
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    k: ("'" + v if isinstance(v, str) and v.startswith(("=", "@", "-", "+")) else v)
                    for k, v in row.items()
                }
            )
        return buf.getvalue()

    def handle(self, r):
        op = r["op"]
        b = self.book
        if op == "live":
            return self.live(r["after"], r["tab"], r["view"])
        if op == "cloud":
            return self.cloud.handle(r)
        if op == "login":
            return self.connections.ensure(ANGEL_NAME, True, r["otp"])
        if op == "resume":
            name = r["provider"]
            if name not in (ANGEL_NAME, *FIELDS):
                raise Problem("Unknown provider.")
            return self.connections.ensure(name, True)
        if op == "broker":
            name = r["provider"]
            if name not in FIELDS:
                raise Problem("Unknown provider.")
            if r.get("pause"):
                self.connections.pause(name)
                return True
            return self.connections.ensure(
                name, True, (r["identity"].strip(), r["secret"].strip()), persist=True
            )
        if op == "chart":
            return self.chart(r["key"], r["sec"])
        if op == "search":
            return self.search(r.get("q", ""), r["group"])
        with self.lock:
            if op == "state":
                self.view += 1
                self.ticks.notify()
                out = self.state(r.get("tab"))
                if r.get("risk") and r.get("tab") == "analytics":
                    out["risk"] = self.risk_view(out, r.get("riskWatch"))
                if r.get("tab") == "chain":
                    out["chain"] = chain_state(self, r.get("selection", {}), time.time())
                return out
            if op == "riskRefresh":
                self.risk_cache.clear()
                return True
            if op == "basket":
                return change_basket(self, r)
            if op == "manual":
                return manual.transact(b, r)
            if op == "notes":
                return b.notes(r)
            if op == "watchlist":
                b.watchlist(r["action"], r.get("name", ""), r.get("index"))
                return True
            if op == "disconnect":
                self.connections.pause(ANGEL_NAME)
            elif op == "refresh":
                self.thread(self.refresh, True)
            elif op in ("select", "watch"):
                k = r["key"]
                if op == "select" or k not in b.s["watch"]:
                    b.info(k)
                if op == "select":
                    b.s["selected"] = k
                elif k in b.s["watch"]:
                    b.s["watch"].remove(k)
                elif len(b.s["watch"]) >= 40:
                    raise Problem("Watchlist is full. Remove a symbol first.")
                else:
                    b.s["watch"].append(k)
                with b.db:
                    b.save()
            elif op == "settings":
                b.update(r)
            elif op == "protect":
                return b.protect(r)
            elif op == "place":
                return b.place(r)
            elif op == "cancel":
                return b.cancel(r["id"])
            elif op == "settle":
                return b.settle(r["key"], r["price"])
            elif op == "export":
                self.exportSelection = r.get("selection", {})
                return self.export(r["table"])
            else:
                raise Problem("Unknown action.")
            return True


def main():
    os.umask(0o077)
    assets = Path(__file__).resolve().parent
    output = threading.Lock()
    try:
        app = Worker(assets, Path(sys.argv[1]))
        app.start()
    except Exception as e:
        print(
            json.dumps(
                dict(
                    fatal=str(e)
                    if isinstance(e, Problem)
                    else "Cannot open local ledger. Check folder permissions."
                )
            ),
            flush=True,
        )
        return

    def reply(msg):
        obj = {"id": msg["id"]}
        try:
            obj["result"] = app.handle(msg["body"])
            line = json.dumps(obj, allow_nan=False, separators=(",", ":"))
        except Exception as e:
            line = json.dumps(
                dict(
                    id=msg["id"],
                    error=str(e)
                    if isinstance(e, Problem)
                    else "Could not complete this request. Check the input or data feed.",
                )
            )
        with output:
            print(line, flush=True)

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=3)
    # Waiting for the next quote must never delay order entry, charts or an account refresh.
    updates = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    for line in sys.stdin.buffer:
        msg = json.loads(line)
        if msg["body"]["op"] == "live":
            updates.submit(reply, msg)
        elif msg["body"]["op"] in ("cloud", "chart", "search", "login", "broker", "resume"):
            pool.submit(reply, msg)
        else:
            reply(msg)
    with app.lock:
        app.book.tick(time.time())
    app.cloud.stopping = True
    app.cloud.wake.set()
    flush = threading.Thread(target=app.cloud.sync, kwargs=dict(final=True), daemon=True)
    flush.start()
    flush.join(timeout=4)
    with app.lock:
        app.book.db.close()
    os._exit(0)


if __name__ == "__main__":
    main()
