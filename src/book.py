"""Single-writer SQLite paper ledger. All monetary values in INR unless specified."""

import json
import math
import manual
import re
import sqlite3
import time
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from markets import (
    Problem,
    current,
    datekey,
    BENCH,
    DEFAULT,
    WATCH,
    global_asset,
    KRAKEN_FX,
    DERIV_PAIRS,
    METALS,
    WORLD_FUTURES,
    DERIV,
)
from analytics import analyze, reduced


def num(x, low=0, high=1e9):
    try:
        n = float(x)
        if math.isfinite(n) and low <= n <= high:
            return n
    except (ValueError, TypeError):
        pass
    raise Problem(f"Enter a value between {low:g} and {high:g}.")


def aligned(x, step):
    return Decimal(str(x)) % Decimal(str(step)) == 0


def terms(i, q, now, fx, connected):
    if i.get("expiry") and i["expiry"] < datekey(now):
        return "Expired"
    if i["form"] == "Reference" or not i["mult"]:
        return "View only"
    if i["src"] not in connected:
        return "Connect feed"
    if not q:
        return "Waiting for price"
    if i["id"].startswith("TD:") and q.get("source") != i["src"]:
        return "Waiting for broker quote"
    if q.get("reference"):
        return "Reference only"
    if q.get("bid") and q.get("ask") and q["bid"] > q["ask"]:
        return "Invalid spread"
    age = now - q["ts"]
    if not -5 <= age <= 30 or now - q["seen"] > 40:
        return "Stale quote"
    if i["src"] == "Angel One":
        t = current(now)
        session = {"CDS": (540, 1020), "MCX": (540, 1439), "NCO": (540, 1439), "NCDEX": (540, 1439)}.get(
            i["ex"], (555, 930)
        )
        if not session[0] <= t.hour * 60 + t.minute < session[1]:
            return "Outside hours"
    if i["ccy"] != "INR" and (
        not fx
        or not 0 < fx.get("rate", 0)
        or not 0 <= (current(now).date() - date.fromisoformat(fx["date"])).days <= 5
    ):
        return "USD/INR unavailable"
    return ""


def margin(i, qty, p, rate, cfg):
    units = abs(qty) * i["mult"] * rate
    if i["form"] == "Future":
        return units * p * cfg["margin"] / 100
    if i["form"] == "Option" and qty < 0:
        return units * (p + (i.get("strike") or p) * cfg["margin"] / 100)
    return units * p


def blank(capital):
    return dict(
        capital=capital,
        started=int(time.time()),
        realized=0,
        fees=0,
        positions={},
        fee=2,
        slip=1,
        margin=20,
        rf=0,
        watch=list(WATCH),
        selected=DEFAULT,
    )


class Book:
    def __init__(self, path, catalog, refs):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
          PRAGMA synchronous=FULL;
          CREATE TABLE IF NOT EXISTS config(k TEXT PRIMARY KEY,v TEXT);
          CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, status TEXT, detail TEXT);
          CREATE TABLE IF NOT EXISTS fills(id INTEGER PRIMARY KEY, detail TEXT);
          CREATE TABLE IF NOT EXISTS marks(t INTEGER PRIMARY KEY,nav REAL,benchmark REAL);
          CREATE TABLE IF NOT EXISTS notes(
            id TEXT PRIMARY KEY,label TEXT NOT NULL,body TEXT NOT NULL,updated INTEGER NOT NULL);
        """)
        self.cat = catalog
        self.refs = refs
        self.s = self.read("book") or blank(1000000)
        if "watchlists" not in self.s:
            self.s["activeList"] = 0
            self.s["watchlists"] = [
                dict(name="My watchlist", keys=list(self.s["watch"])),
                dict(name="Indian equities", keys=[k for k in WATCH if k.startswith("NSE:")]),
                dict(
                    name="Indices",
                    keys=[
                        k
                        for k in (
                            BENCH,
                            "NSE:Nifty Bank",
                            "BSE:SENSEX",
                            "NSE:Nifty Fin Service",
                            "NSE:Nifty Next 50",
                            "NSE:India VIX",
                        )
                        if k in catalog
                    ],
                ),
                dict(name="US & ETFs", keys=["TD:" + s for s in ("AAPL", "MSFT", "NVDA", "SPY", "QQQ")]),
                dict(name="Currencies", keys=["TD:" + s for s in ("EUR/USD", "GBP/USD", "USD/INR")]),
                dict(
                    name="Crypto",
                    keys=[
                        k
                        for k in (
                            DEFAULT,
                            "COIN:ETH-USD",
                            "COIN:SOL-USD",
                            "COIN:XRP-USD",
                            "COIN:ADA-USD",
                            "COIN:DOGE-USD",
                        )
                        if k in catalog
                    ],
                ),
            ]
        fx_keys = ["KFX:" + sym for sym in KRAKEN_FX if "KFX:" + sym in catalog]
        if fx_keys and not self.s.get("krakenListAdded"):
            if not any(row["name"].casefold() == "live fx" for row in self.s["watchlists"]):
                self.s["watchlists"].append(dict(name="Live FX", keys=fx_keys))
            self.s["krakenListAdded"] = True
            if self.read("book"):
                with self.db:
                    self.save()
        # Upgrade the unmodified preset only. Respect custom lists and removals.
        if not self.s.get("derivPreset"):
            for listing in self.s["watchlists"]:
                if listing == dict(name="Currencies", keys=["TD:EUR/USD", "TD:GBP/USD", "TD:USD/INR"]):
                    listing["keys"] = ["TD:" + pair for pair in DERIV_PAIRS[:4]] + ["TD:USD/INR"]
            self.s["derivPreset"] = True
            self.s["watch"] = self.s["watchlists"][self.s["activeList"]]["keys"]
            if self.read("book"):
                with self.db:
                    self.save()
        self.s["watch"] = self.s["watchlists"][self.s["activeList"]]["keys"]
        self.preset_lists()
        self.fx = self.read("fx")
        self.prices = self.read("prices") or {}
        for k, x in self.s["positions"].items():
            if k.startswith("TD:"):
                x["instrument"] = self.info(k)
        for k, q in list(self.prices.items()):
            if k.startswith("TD:") and q.get("source") != self.info(k)["src"]:
                # Retain the last known valuation, never trade against a legacy mark.
                q.update(reference=True, stream=False, seen=0)
        self.connected = {"Coinbase"}
        self.pending = {
            n: json.loads(v)
            for n, v in self.db.execute("select id,detail from orders where status='Open' order by id")
        }
        self.lastsave = 0
        if not self.read("book"):
            with self.db:
                self.save()
                self.db.execute(
                    "insert into marks values(?,?,NULL)", (self.s["started"], self.s["capital"])
                )

    def preset_lists(self):
        # Only untouched presets roll. Never roll an order, a holding or a selected contract.
        day = datekey()
        groups = {"CDS": {}, "MCX": {}, "NCO": {}, "NCDEX": {}}
        for i in self.cat.values():
            if (
                i["ex"] not in groups
                or i["form"] != "Future"
                or not i.get("expiry")
                or i["expiry"] < day
                or i["asset"] not in ("FX", "Commodity")
            ):
                continue
            # The monthly CDS series generally has better coverage than the weekly series.
            if i["ex"] == "CDS" and not re.search(r"[A-Z]{3}FUT$", i["sym"]):
                continue
            closest = groups[i["ex"]]
            if i["root"] not in closest or i["expiry"] < closest[i["root"]]["expiry"]:
                closest[i["root"]] = i
        lists = self.s["watchlists"]
        presets = self.s.setdefault("marketPresets", {})
        if "Currencies" not in presets:
            old = ["TD:" + s for s in DERIV_PAIRS[:4]] + ["TD:USD/INR"]
            for row in lists:
                if row["name"] == "Currencies" and row["keys"] == old:
                    row["keys"] = ["TD:" + s for s in DERIV_PAIRS + ["USD/INR", "EUR/INR", "GBP/INR"]]
            presets["Currencies"] = True

        def apply(name, keys):
            match = next((r for r in lists if r["name"].casefold() == name.casefold()), None)
            if name not in presets:
                if not match and keys:
                    lists.append(dict(name=name, keys=keys))
                    presets[name] = list(keys)
                elif match:
                    presets[name] = None
            elif match and keys and match["keys"] == presets[name]:
                match["keys"] = keys
                presets[name] = list(keys)

        apply("World futures", ["WORLD:" + s for s in WORLD_FUTURES])
        apply("Global metals", ["TD:" + s for s in METALS])
        priority = "USDINR EURINR GBPINR JPYINR GOLD GOLDM SILVER SILVERM CRUDEOIL CRUDEOILM NATURALGAS NATGASMINI COPPER ALUMINIUM ZINC LEAD NICKEL".split()
        for ex, roots in groups.items():
            ordered = sorted(roots, key=lambda r: (priority.index(r) if r in priority else 100, r))
            apply(ex + " futures", [roots[r]["id"] for r in ordered[:40]])
        self.s["watch"] = lists[self.s["activeList"]]["keys"]
        if self.read("book"):
            with self.db:
                self.save()

    def read(self, k):
        row = self.db.execute("select v from config where k=?", (k,)).fetchone()
        return json.loads(row[0]) if row else None

    def write(self, k, v):
        self.db.execute("insert or replace into config values(?,?)", (k, json.dumps(v, allow_nan=False)))

    def save(self):
        self.write("book", self.s)

    def notes(self, request):
        action = request["action"]
        if action == "list":
            return [
                dict(id=k, label=label, body=body, updated=updated)
                for k, label, body, updated in self.db.execute(
                    "SELECT id,label,body,updated FROM notes ORDER BY updated DESC,rowid DESC"
                )
            ]
        key = request.get("id", "")
        if (
            not isinstance(key, str)
            or len(key) > 250
            or not key.startswith(("holding:", "position:", "strategy:", "basket:", "template:"))
        ):
            raise Problem("Select a holding, position or strategy.")
        if action == "save":
            text = request.get("body")
            label = request.get("label")
            if (
                not isinstance(text, str)
                or len(text) > 12000
                or not isinstance(label, str)
                or len(label) > 250
            ):
                raise Problem("Use up to 12,000 characters per note.")
            with self.db:
                if text.strip():
                    self.db.execute(
                        "INSERT OR REPLACE INTO notes VALUES (?,?,?,?)",
                        (key, label, text, int(time.time())),
                    )
                else:
                    self.db.execute("DELETE FROM notes WHERE id=?", (key,))
        elif action != "get":
            raise Problem("Unknown note action.")
        row = self.db.execute("SELECT label,body,updated FROM notes WHERE id=?", (key,)).fetchone()
        label, body, updated = row or ("", "", None)
        return dict(id=key, label=label, body=body, updated=updated)

    def copy_note(self, source, target, label):
        self.db.execute(
            "INSERT OR IGNORE INTO notes SELECT ?,?,body,updated FROM notes WHERE id=?",
            (target, label, source),
        )

    def watchlist(self, action, name="", index=None):
        lists = self.s["watchlists"]
        active = self.s["activeList"]
        if action in ("create", "rename"):
            name = " ".join(str(name).split())
            if not 1 <= len(name) <= 30:
                raise Problem("Choose a name of 1–30 characters.")
            if any(
                row["name"].casefold() == name.casefold() and (action == "create" or j != active)
                for j, row in enumerate(lists)
            ):
                raise Problem("That watchlist already exists.")
            if action == "create":
                active = len(lists)
                lists.append(dict(name=name, keys=[]))
            else:
                lists[active]["name"] = name
        elif action == "switch" and type(index) is int and 0 <= index < len(lists):
            active = index
        elif action == "delete" and index == active:
            if len(lists) == 1:
                raise Problem("Keep at least one watchlist.")
            lists.pop(active)
            active = max(0, active - 1)
        else:
            raise Problem("Choose an existing watchlist.")
        self.s.update(activeList=active, watch=lists[active]["keys"])
        with self.db:
            self.save()

    def info(self, k):
        if k in self.cat:
            return self.cat[k]
        if k.startswith("TD:"):
            return global_asset(k[3:])
        if k in self.s["positions"]:
            return self.s["positions"][k]["instrument"]
        raise Problem("Instrument unavailable. Search the updated list.")

    def keys(self):
        return list(
            dict.fromkeys(
                [
                    self.s["selected"],
                    BENCH,
                    *self.s["positions"],
                    *[o["key"] for o in self.pending.values()],
                    *self.s["watch"],
                ]
            )
        )

    def getq(self, k):
        a = self.prices.get(k)
        b = self.refs.get(k)
        if b and (not a or b["ts"] > a["ts"]):
            return b
        return a

    def bridge(self, i):
        c = i["ccy"]
        if c in ("USD", "INR"):
            return None
        return "TD:" + (c + "/USD" if c in ("GBP", "NZD", "AUD") else "USD/" + c)

    def ready(self, i, now):
        reason = terms(i, self.getq(i["id"]), now, self.fx, self.connected)
        key = self.bridge(i)
        if not reason and key:
            q = self.getq(key)
            if (
                not q
                or q.get("source") != DERIV
                or q.get("reference")
                or not -5 <= now - q["ts"] <= 30
                or now - q.get("seen", 0) > 40
            ):
                return "Waiting for FX conversion"
        return reason

    def rate(self, i):
        if i["ccy"] == "INR":
            return 1
        usd = (self.fx or {}).get("rate")
        key = self.bridge(i)
        if not key or not usd:
            return usd
        q = self.getq(key)
        if not q or q.get("source") != DERIV:
            return None
        return usd * q["p"] if key.endswith("/USD") else usd / q["p"]

    @staticmethod
    def price_gain(i, price, rate, x):
        if i["asset"] == "FX" and i["form"] == "Spot":
            return (price - x["avg"]) * rate
        return price * rate - x["cost"]

    def values(self, now):
        s = self.s
        rows = []
        gross = net = unreal = used = 0
        for k, x in s["positions"].items():
            i = x["instrument"]
            qty = x["qty"]
            q = self.getq(k)
            price = q["p"] if q else x["avg"]
            rate = self.rate(i) or x["cost"] / x["avg"]
            value = qty * i["mult"] * price * rate
            pnl = qty * i["mult"] * self.price_gain(i, price, rate, x)
            collateral = margin(i, qty, price, rate, s)
            gross += abs(value)
            net += value
            unreal += pnl
            used += collateral
            rows.append(
                dict(
                    key=k,
                    sym=i["sym"],
                    asset=i["asset"],
                    positionId="position:" + str(x.get("opened", 0)) + ":" + k,
                    ex=i["ex"],
                    qty=qty,
                    avg=x["avg"],
                    price=price,
                    ccy=i["ccy"],
                    value=value,
                    pnl=pnl,
                    used=collateral,
                    reason=self.ready(i, now),
                    mult=i["mult"],
                    ts=q["ts"] if q else None,
                )
            )
        for row in manual.holdings(self, now):
            gross += row["value"]
            net += row["value"]
            unreal += row["pnl"]
            used += row["used"]
            rows.append(row)
        nav = s["capital"] + s["realized"] - s["fees"] + unreal
        return dict(
            nav=nav,
            free=nav - used,
            used=used,
            unreal=unreal,
            gross=gross,
            net=net,
            rows=rows,
            pnl=nav - s["capital"],
            realized=s["realized"] - s["fees"],
        )

    def update(self, request):
        s = self.s
        cfg = {
            k: num(request[k], a, b)
            for k, a, b in [
                ("capital", 100, 1e12),
                ("fee", 0, 1000),
                ("slip", 0, 1000),
                ("margin", 1, 100),
                ("rf", 0, 100),
            ]
        }
        if cfg["capital"] != s["capital"] and (
            self.pending
            or s.get("manualActivity")
            or self.db.execute("select 1 from fills limit 1").fetchone()
        ):
            raise Problem(
                "Starting cash is locked after a trade or manual entry, or while orders are open."
            )
        if cfg["margin"] != s["margin"] and (s["positions"] or self.pending):
            raise Problem("Close positions and cancel orders before changing margin.")
        with self.db:
            if cfg["capital"] != s["capital"]:
                self.db.execute("update marks set nav=?", (cfg["capital"],))
            s.update(cfg)
            self.save()

    def validate(self, r, now):
        k = r["key"]
        i = self.info(k)
        reason = self.ready(i, now)
        side, kind, tif = r["side"], r["kind"], r.get("tif", "GTC")
        if (
            side not in ("Buy", "Sell")
            or kind not in ("Market", "Limit", "Stop", "Stop limit")
            or tif not in ("GTC", "DAY", "IOC")
        ):
            raise Problem("Invalid order type.")
        if reason in ("View only", "Expired", "Connect feed") or (
            reason and (kind == "Market" or tif == "IOC")
        ):
            raise Problem(reason)
        qty = num(r["qty"], i["step"])
        if qty < i.get("minQty", 0) and qty != abs(self.s["positions"].get(k, {}).get("qty", 0)):
            raise Problem(f"Minimum order size is {i['minQty']} units.")
        if not aligned(qty, i["step"]):
            raise Problem("Quantity must be a multiple of " + str(i["step"]) + ".")
        order = dict(
            key=k,
            sym=i["sym"],
            ex=i["ex"],
            ccy=i["ccy"],
            side=side,
            qty=qty,
            kind=kind,
            tif="IOC" if kind == "Market" else tif,
            time=int(now),
            status="Open",
            triggered=False,
            reduce=bool(r.get("reduce")),
        )
        for field, enabled in [
            ("limit", kind in ("Limit", "Stop limit")),
            ("stop", kind.startswith("Stop")),
        ]:
            if enabled:
                p = num(r.get(field), i["tick"])
                if not aligned(p, i["tick"]):
                    raise Problem("Prices must follow tick size " + str(i["tick"]) + ".")
                order[field] = p
        if order["reduce"]:
            held = self.s["positions"].get(k, {}).get("qty", 0)
            if held * (1 if side == "Buy" else -1) >= 0 or qty > abs(held):
                raise Problem("Reduce-only quantity exceeds opposite position.")
        return order

    def record(self, o):
        self.db.execute(
            "update orders set status=?, detail=? where id=?", (o["status"], json.dumps(o), o["id"])
        )
        if o["status"] == "Open":
            self.pending[o["id"]] = o
        else:
            self.pending.pop(o["id"], None)
        return o

    def finish(self, o, status, reason=""):
        o.update(status=status, reason=reason)
        return self.record(o)

    def cancel(self, n):
        if n not in self.pending:
            raise Problem("This order is no longer open.")
        with self.db:
            o = self.pending[n]
            if o.get("peer") in self.pending:
                self.finish(self.pending[o["peer"]], "Cancelled", "Linked exit cancelled")
            return self.finish(o, "Cancelled")

    def protect(self, r, now=None):
        now = now or time.time()
        k = r["key"]
        x = self.s["positions"].get(k)
        if not x:
            raise Problem("Position already closed.")
        if any(o["key"] == k and o.get("peer") for o in self.pending.values()):
            raise Problem("Cancel the existing pair before adding new exits.")
        if len(self.pending) > 98:
            raise Problem("Cancel an order to make room for two exits.")
        i = self.info(k)
        if self.ready(i, now):
            raise Problem("A fresh quote is required to attach exits.")
        p = self.getq(k)["p"]
        direction = 1 if x["qty"] > 0 else -1
        side = "Sell" if direction == 1 else "Buy"
        take = num(r["limit"])
        stop = num(r["stop"])
        if direction * (take - p) <= 0 or direction * (p - stop) <= 0:
            raise Problem(
                "Place the target on the profit side of the last price and the stop on the loss side."
            )
        common = dict(side=side, qty=abs(x["qty"]), key=k, reduce=True, tif="GTC")
        a = self.validate(dict(common, kind="Limit", limit=take), now)
        b = self.validate(dict(common, kind="Stop", stop=stop), now)
        with self.db:
            for o in (a, b):
                o["id"] = self.db.execute("insert into orders(status) values('Open')").lastrowid
            a["peer"] = b["id"]
            b["peer"] = a["id"]
            self.record(a)
            self.record(b)
        return [a, b]

    def place(self, r, now=None):
        now = now or time.time()
        o = self.validate(r, now)
        if len(self.pending) >= 100 and not r.get("replace"):
            raise Problem("Cancel an open order first. Limit is 100.")
        with self.db:
            if r.get("replace"):
                prior = self.pending.get(r["replace"])
                if not prior or prior["key"] != o["key"]:
                    raise Problem("Original order no longer open.")
                if prior.get("peer"):
                    raise Problem("Cancel and recreate linked exits together.")
                self.finish(prior, "Replaced")
            o["id"] = self.db.execute("insert into orders(status) values(?)", ("Open",)).lastrowid
            self.record(o)
            self.match(o, now)
            if o["status"] == "Open" and o["tif"] == "IOC":
                self.finish(o, "Cancelled", "No matching price")
            self.save()
            self.snapshot(now)
        return o

    def match(self, o, now):
        if o["id"] not in self.pending:
            return
        k = o["key"]
        if o["tif"] == "DAY" and datekey(o["time"]) != datekey(now):
            return self.finish(o, "Expired", "End of IST day")
        try:
            i = self.info(k)
        except Problem:
            return self.finish(o, "Expired", "Instrument removed")
        if i.get("expiry") and i["expiry"] < datekey(now):
            return self.finish(o, "Expired", "Contract expired")
        if self.ready(i, now):
            return
        q = self.getq(k)
        sign = 1 if o["side"] == "Buy" else -1
        if "stop" in o and not o["triggered"]:
            if (q["p"] - o["stop"]) * sign < 0:
                return
            o["triggered"] = True
            self.record(o)
        base = q.get("ask" if sign > 0 else "bid") or q["p"]
        if "limit" in o and (base - o["limit"]) * sign > 1e-10:
            return
        tick = Decimal(str(i["tick"]))
        raw = Decimal(str(base)) * (1 + sign * Decimal(str(self.s["slip"])) / 10000)
        price = float(
            (raw / tick).to_integral_value(rounding=ROUND_CEILING if sign > 0 else ROUND_FLOOR) * tick
        )
        if "limit" in o:
            price = min(o["limit"], price) if sign > 0 else max(o["limit"], price)
        if price <= 0:
            return self.finish(o, "Rejected", "Invalid execution price")
        self.fill(o, i, price, base, now)

    def fill(self, o, i, price, base, now):
        s = self.s
        k = o["key"]
        rate = self.rate(i)
        mult = i["mult"]
        add = o["qty"] * (1 if o["side"] == "Buy" else -1)
        old = s["positions"].get(k, dict(qty=0, avg=0, cost=0, fees=0))
        held = old["qty"]
        if held and old["instrument"]["mult"] != mult:
            return self.finish(o, "Rejected", "Contract size changed")
        new = float(Decimal(str(add)) + Decimal(str(held)))
        close = min(abs(add), abs(held)) if add * held < 0 else 0
        if o["reduce"] and close != abs(add):
            return self.finish(o, "Rejected", "Reduce-only position changed")
        if i["asset"] == "Bonds" and new < 0:
            return self.finish(o, "Rejected", "Bonds are long only")
        unit = price * rate
        value = abs(add) * mult * unit
        if value / rate < i.get("minimum", 0) and new != 0:
            return self.finish(o, "Rejected", "Below product minimum")
        fee = value * s["fee"] / 10000
        gross = close * mult * self.price_gain(i, price, rate, old) * (1 if held > 0 else -1)
        openfee = old["fees"] * (close / abs(held)) if held else 0
        exitfee = fee * close / abs(add)
        left = abs(held) - close
        added = abs(add) - close
        if new:
            cost = (left * old["cost"] + added * unit) / abs(new)
            avg = (left * old["avg"] + added * price) / abs(new)
            x = dict(
                qty=new,
                avg=avg,
                cost=cost,
                fees=old["fees"] - openfee + fee - exitfee,
                instrument=i,
                opened=old.get("opened", 0) if held * new > 0 else o["id"],
            )
        if added:
            a = self.values(now)
            mark = self.getq(k)["p"]
            impact = add * mult * (mark * rate - unit) - fee
            free = a["free"] + impact + margin(i, held, mark, rate, s) - margin(i, new, mark, rate, s)
            if free < -0.000001:
                return self.finish(o, "Rejected", "Insufficient available cash or collateral")
        if new:
            s["positions"][k] = x
        else:
            s["positions"].pop(k, None)
        s["realized"] += gross
        s["fees"] += fee
        fill = dict(
            id=o["id"],
            key=k,
            sym=i["sym"],
            ex=i["ex"],
            time=int(now),
            side=o["side"],
            qty=abs(add),
            price=price,
            ccy=i["ccy"],
            fx=rate,
            mult=mult,
            value=value,
            fee=fee,
            gross=gross,
            closed=close,
            net=gross - openfee - exitfee if close else 0,
            slip=(price - base) * add * rate * mult,
            source=o.get("source") or self.getq(k)["source"],
            quoteTime=self.getq(k)["ts"] if self.getq(k) else None,
        )
        if "basket" in o:
            fill.update(basket=o["basket"], strategy=o["strategy"])
        self.db.execute("insert into fills values(?,?)", (o["id"], json.dumps(fill)))
        o.update(price=price, filled=int(now))
        # Any reduction can invalidate resting exit sizes. Never let a stale exit
        # reopen a position or silently carry over into the next trade.
        for other in list(self.pending.values()):
            if other["id"] == o["id"] or other["key"] != k or not other.get("reduce"):
                continue
            if other.get("peer") == o["id"] or new * held <= 0:
                self.finish(
                    other,
                    "Cancelled",
                    "Linked exit filled" if other.get("peer") == o["id"] else "Position closed",
                )
            elif abs(new) < other["qty"]:
                other["qty"] = abs(new)
                self.record(other)
        return self.finish(o, "Filled")

    def settle(self, k, price):
        now = time.time()
        x = self.s["positions"].get(k)
        if not x or not x["instrument"].get("expiry") or x["instrument"]["expiry"] >= datekey(now):
            raise Problem("Only expired contracts can be settled manually.")
        i = x["instrument"]
        price = num(price, 0 if i["form"] == "Option" else i["tick"])
        o = dict(
            key=k,
            sym=i["sym"],
            ex=i["ex"],
            ccy=i["ccy"],
            time=int(now),
            side="Sell" if x["qty"] > 0 else "Buy",
            qty=abs(x["qty"]),
            kind="Settlement",
            reduce=True,
            source="Manual settlement",
        )
        with self.db:
            o["id"] = self.db.execute("insert into orders(status) values(?)", ("Open",)).lastrowid
            self.fill(o, i, price, price, now)
            self.save()
            self.snapshot(now)
        return o

    def snapshot(self, now):
        # Keep the original capital observation and one last mark per minute.
        b = self.getq(BENCH)
        mark = b["p"] if b and datekey(b["ts"]) == datekey(now) and b["ts"] <= now + 5 else None
        t = max(int(now) // 60 * 60, self.s["started"] + 1)
        self.db.execute("insert or replace into marks values(?,?,?)", (t, self.values(now)["nav"], mark))
        self.write("prices", {k: self.prices[k] for k in self.keys() if k in self.prices})
        if self.fx:
            self.write("fx", self.fx)
        self.lastsave = now

    def tick(self, now):
        with self.db:
            changed = False
            for o in list(self.pending.values()):
                self.match(o, now)
                changed |= o["status"] == "Filled"
            if changed:
                self.save()
            if changed or now - self.lastsave >= 30:
                self.snapshot(now)

    def history(self, table, limit=""):
        if table not in ("orders", "fills"):
            raise Problem("Unknown table")
        return [
            json.loads(r[0])
            for r in self.db.execute("select detail from " + table + " order by id desc " + limit)
        ]

    def report(self, now):
        points = list(self.db.execute("select t,nav,benchmark from marks order by t"))
        account = self.values(now)
        bench = self.getq(BENCH)
        value = (
            bench["p"]
            if bench and datekey(bench["ts"]) == datekey(now) and bench["ts"] <= now + 5
            else None
        )
        point = (int(now), account["nav"], value)
        if point[0] > points[-1][0]:
            points.append(point)
        elif point[0] == points[-1][0] and len(points) > 1:
            points[-1] = point
        stats = analyze(points, self.history("fills"), self.s["capital"], self.s["rf"])
        rows = account["rows"]
        total = sum(abs(r["value"]) for r in rows)
        weights = [abs(r["value"]) / total for r in rows] if total else []
        if weights:
            hhi = sum(w * w for w in weights)
            stats.update(
                largest=max(weights),
                concentration=hhi,
                effective=1 / hhi,
                grossLong=sum(r["value"] for r in rows if r["qty"] > 0),
                grossShort=-sum(r["value"] for r in rows if r["qty"] < 0),
            )
        return dict(stats=stats, curve=reduced(points))
