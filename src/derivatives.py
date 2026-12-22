"""Expiry-specific derivative chains, model estimates and atomic local baskets."""

import copy
import csv
import io
import math
import time
import uuid
import zipfile
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from markets import Problem, IST, datekey, pos
from book import num, aligned

EXCHANGES = ("NFO", "BFO", "MCX", "CDS", "NCO", "NCDEX")


def group_index(cat):
    by_root = {}
    spots = {}
    for i in cat.values():
        if i["form"] not in ("Future", "Option"):
            if i["ex"] in ("NSE", "BSE", "CDS") and (
                i["form"] == "Reference" or i["id"].endswith("-EQ") or i["ex"] == "BSE"
            ):
                spots[(i["ex"], i["root"])] = i["id"]
            continue
        if not i.get("expiry"):
            continue
        g = by_root.setdefault((i["ex"], i["root"]), {"futures": [], "options": {}})
        if i["form"] == "Future":
            g["futures"].append(i["id"])
        elif i.get("cp") and i["strike"]:
            chain = g["options"].setdefault(i["expiry"], {})
            chain.setdefault(i["strike"], {})[i["cp"]] = i["id"]
    for (ex, root), g in by_root.items():
        g["futures"].sort(key=lambda k: cat[k]["expiry"])
        g["spot"] = spots.get(({"NFO": "NSE", "BFO": "BSE", "CDS": "CDS"}.get(ex), root))
    return by_root


def normal(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


@lru_cache(maxsize=8192)
def greeks(price, underlying, k, t, rate, cp, forward=False):
    """European IV inversion. Vega and rho per percentage point, theta per day."""
    if not price or not underlying or not k or t <= 0:
        return None
    side = 1 if cp == "CE" else -1
    discount = math.exp(-rate * t)
    future = underlying if forward else underlying / discount
    bound = discount * max(side * (future - k), 0)
    if price <= bound + 1e-7 or price >= discount * (future if side == 1 else k):
        return None
    root = math.sqrt(t)

    def calc(vol):
        d1 = (math.log(future / k) + vol * vol * t / 2) / (vol * root)
        d2 = d1 - vol * root
        return discount * side * (future * normal(side * d1) - k * normal(side * d2)), d1, d2

    low, high = 1e-7, 8.0
    if calc(high)[0] < price:
        return None
    for _ in range(40):
        mid = (low + high) / 2
        if calc(mid)[0] < price:
            low = mid
        else:
            high = mid
    v = (low + high) / 2
    _, d1, d2 = calc(v)
    density = math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi)
    scale = discount if forward else 1
    carry = side * k * discount * normal(side * d2)
    theta = -scale * underlying * density * v / (2 * root) + rate * (price if forward else -carry)
    return dict(
        iv=v * 100,
        delta=scale * side * normal(side * d1),
        gamma=scale * density / (underlying * v * root),
        vega=scale * underlying * density * root / 100,
        theta=theta / 365,
        rho=(-price if forward else carry) * t / 100,
    )


def aggregate(rows):
    calls = puts = volc = volp = co = po = 0
    n = nv = 0
    pain = []
    walls = {"CE": [], "PE": []}
    for row in rows:
        k = row["k"]
        for cp in ("CE", "PE"):
            item = row.get(cp)
            if not item:
                continue
            co += 1
            q = item.get("q") or {}
            oi, v = q.get("oi"), q.get("volume")
            if oi is not None:
                n += 1
                if cp == "CE":
                    calls += oi
                else:
                    puts += oi
                w = oi * (item.get("mult") or 1) if q.get("lots") else oi
                pain.append((k, w, cp))
                if oi:
                    walls[cp].append((oi, k))
            if v is not None:
                nv += 1
                if cp == "CE":
                    volc += v
                else:
                    volp += v
            if q.get("p"):
                po += 1
    # Minimum combined intrinsic payout by rolling across the sorted strikes.
    best = None
    if calls and puts and n == co:
        payout = sum(k * w for k, w, c in pain if c == "PE")
        slope = -sum(w for k, w, c in pain if c == "PE")
        prior = 0
        weights = defaultdict(float)
        for k, w, c in pain:
            weights[k] += w
        for k in sorted(weights):
            payout += slope * (k - prior)
            if best is None or payout < best[0]:
                best = (payout, k)
            slope += weights[k]
            prior = k
    return dict(
        total=co,
        priced=po,
        oiCount=n,
        volCount=nv,
        callOI=calls,
        putOI=puts,
        callVolume=volc,
        putVolume=volp,
        pcr=puts / calls if calls else None,
        volumePcr=volp / volc if volc else None,
        pain=best[1] if best else None,
        callWall=max(walls["CE"])[1] if walls["CE"] else None,
        putWall=max(walls["PE"])[1] if walls["PE"] else None,
    )


def normalize_legs(book, legs):
    if not isinstance(legs, list) or not 1 <= len(legs) <= 12:
        raise Problem("Choose 1 to 12 legs.")
    keys = set()
    result = []
    for leg in legs:
        k = leg["key"]
        i = book.info(k)
        if k in keys:
            raise Problem("Combine duplicate instruments into one leg.")
        if i["form"] == "Reference" or not i["mult"]:
            raise Problem("This contract is view only.")
        if leg["side"] not in ("Buy", "Sell"):
            raise Problem("Invalid side.")
        qty = num(leg["qty"], i["step"])
        if not aligned(qty, i["step"]):
            raise Problem("Check quantity step for " + i["sym"] + ".")
        keys.add(k)
        result.append(dict(key=k, side=leg["side"], qty=qty))
    return result


def execute(book, legs, name, now=None):
    """Simulate an immediate all-or-none basket in a single SQLite transaction."""
    now = now or time.time()
    legs = normalize_legs(book, legs)
    orders = [book.validate(dict(leg, kind="Market"), now) for leg in legs]
    group = uuid.uuid4().hex[:10]
    original = copy.deepcopy((book.s, book.pending, book.lastsave))
    try:
        with book.db:
            for o in orders:
                o.update(basket=group, strategy=name[:60])
                o["id"] = book.db.execute("insert into orders(status) values('Open')").lastrowid
                book.record(o)
                book.match(o, now)
                if o["status"] != "Filled":
                    raise Problem(o["sym"] + " · " + o.get("reason", "No fresh price."))
            book.save()
            book.snapshot(now)
    except Exception:
        book.s, book.pending, book.lastsave = original
        raise
    return dict(basket=group, count=len(orders))


def payoff(legs, prices, center):
    """Exact piecewise-linear expiry extrema and zero crossings on S >= 0."""
    if not legs or len(legs) != len(prices):
        return
    if len({(i["root"], i["expiry"], i["ex"]) for i, d in legs}) != 1:
        return
    strikes = sorted(set(i["strike"] for i, d in legs if i["form"] == "Option"))
    if not strikes:
        return

    def value(s):
        return sum(
            d
            * (
                (
                    s
                    if i["form"] == "Future"
                    else max(0, (s - i["strike"]) * (1 if i["cp"] == "CE" else -1))
                )
                - p
            )
            for (i, d), p in zip(legs, prices)
        )

    slope = sum(d for i, d in legs if i["form"] == "Future" or i["cp"] == "CE")
    points = [0] + strikes
    vals = [value(k) for k in points]
    roots = []
    for j, (x, y) in enumerate(zip(points, vals)):
        if abs(y) < 1e-6:
            roots.append(x)
        if j and vals[j - 1] * y < 0:
            roots.append(x - (x - points[j - 1]) * y / (y - vals[j - 1]))
    if slope and vals[-1] * slope < 0:
        roots.append(points[-1] - vals[-1] / slope)
    center = center or strikes[len(strikes) // 2]
    width = max(center * 0.04, 1.4 * max(abs(x - center) for x in strikes + roots))
    a = max(center - width, 0)
    b = center + width
    xs = sorted(set([a + (b - a) * j / 100 for j in range(101)] + strikes + roots))
    return dict(
        low=min(vals) if slope >= 0 else None,
        high=max(vals) if slope <= 0 else None,
        roots=roots,
        curve=[[x, value(x)] for x in xs],
    )


def strategy(book, legs, lookup, center, now):
    rows = []
    priced = []
    prem = 0
    cost = 0
    gross = 0
    entries = []
    allfresh = True
    hasRisk = True
    total = dict(delta=0, gamma=0, vega=0, theta=0, rho=0)
    for raw in legs:
        k = raw["key"]
        try:
            i = book.info(k)
        except Problem:
            rows.append(dict(**raw, sym=k, reason="Unavailable"))
            allfresh = hasRisk = False
            continue
        q = book.getq(k) or {}
        side = 1 if raw["side"] == "Buy" else -1
        qty = raw["qty"]
        rate = book.rate(i)
        mult = (i["mult"] or 0) * qty * side
        base = q.get("ask" if side == 1 else "bid") or q.get("p")
        why = book.ready(i, now)
        row = dict(
            **raw,
            sym=i["sym"],
            ex=i["ex"],
            root=i.get("root"),
            asset=i["asset"],
            ccy=i["ccy"],
            reason=why,
            p=base,
            mult=i["mult"],
            step=i["step"],
        )
        rows.append(row)
        if why:
            allfresh = False
        if not base or not rate:
            hasRisk = False
            continue
        value = base * mult * rate
        row["value"] = value
        if i["form"] != "Future":
            prem += value
        gross += abs(value)
        cost += abs(value) * (book.s["fee"] + book.s["slip"]) / 10000
        if i["form"] not in ("Future", "Option"):
            hasRisk = False
            continue
        entries.append((i, mult))
        priced.append(base)
        gr = lookup.get(k)
        if i["form"] == "Future":
            total["delta"] += mult
        elif gr:
            for metric in total:
                total[metric] += gr[metric] * mult
        else:
            hasRisk = False
    complete = all("value" in r for r in rows)
    return dict(
        rows=rows,
        premium=prem if complete else None,
        gross=gross if complete else None,
        costs=cost if complete else None,
        ready=bool(rows) and allfresh and complete,
        risk=total if hasRisk and rows and len({i["root"] for i, d in entries}) == 1 else None,
        payoff=payoff(entries, priced, center) if len(entries) == len(rows) else None,
    )


def chain_state(worker, request, now):
    b = worker.book
    cat = b.cat
    idx = worker.idx
    ex = request.get("exchange", "NFO")
    groupkeys = sorted(root for segment, root in idx if segment == ex)
    if not groupkeys:
        raise Problem("No contracts in segment.")
    root = request.get("root", "NIFTY")
    if root not in groupkeys:
        root = next((s for s in ["NIFTY", "SENSEX", "GOLD", "USDINR"] if s in groupkeys), groupkeys[0])
    g = idx[ex, root]
    spot = g["spot"]
    exp = sorted(d for d in g["options"] if d >= datekey(now))
    expiry = request.get("expiry")
    if expiry not in exp:
        expiry = exp[0] if exp else ""
    mapping = g["options"].get(expiry, {})
    strikes = sorted(mapping)
    futures = [k for k in g["futures"] if cat[k]["expiry"] >= datekey(now)]
    fut = next((k for k in futures if cat[k]["expiry"] >= expiry), futures[-1] if futures else None)
    keys = [k for s in strikes for k in mapping[s].values()]
    # Never sum today's units with prior-day quantities or combine exchange dates.
    stamps = [b.getq(k)["ts"] for k in keys if b.getq(k)]
    end = max(stamps, default=None)
    asof = datekey(end) if end else None

    def match(k):
        q = b.getq(k)
        return q if q and (not asof or datekey(q["ts"]) == asof) else {}

    qs = match(spot)
    qf = match(fut)
    spotPrice = qs.get("p") or next(
        (match(k)["underlying"] for k in keys if match(k).get("underlying")), None
    )
    u = spotPrice or qf.get("p")
    is_forward = not spotPrice or ex in ("MCX", "NCO", "NCDEX")
    anchor = pos(request.get("anchor")) or u
    atm = min(strikes, key=lambda s: abs(s - anchor)) if strikes and anchor else None
    # Subscribe near the active strike first without changing the displayed strike order.
    center = pos(request.get("focus")) or atm
    near = sorted(strikes, key=lambda s: abs(s - center)) if center else strikes
    ordered = [k for s in near for k in mapping[s].values()]
    worker.chainKeys = list(dict.fromkeys(k for k in [spot, fut, *futures, *ordered] if k and k in cat))
    worker.chainUntil = now + 20
    lookup = {}
    rows = []
    fresh = 0
    ts = []
    if expiry:
        closing = contract_close(dict(ex=ex, expiry=expiry))
    for s in strikes:
        row = {"k": s}
        for cp, k in mapping[s].items():
            i = cat[k]
            q = match(k)
            gr = None
            if q:
                ts.append(q["ts"])
                if u:
                    gr = greeks(
                        q.get("p"), u, s, (closing - q["ts"]) / 31536000, b.s["rf"] / 100, cp, is_forward
                    )
                if not b.ready(i, now):
                    fresh += 1
                prev = b.refs.get(k)
                if (
                    prev
                    and prev["ts"] < q["ts"]
                    and datekey(prev["ts"]) != datekey(q["ts"])
                    and prev.get("oi") is not None
                    and q.get("oi") is not None
                ):
                    q = dict(q, oiChange=q["oi"] - prev["oi"])
            lookup[k] = gr
            row[cp] = dict(key=k, sym=i["sym"], mult=i["mult"], q=q, greeks=gr)
        rows.append(row)
    summary = aggregate(rows)
    if atm:
        pair = next(row for row in rows if row["k"] == atm)
        values = [pair.get(cp, {}).get("q", {}).get("p") for cp in ["CE", "PE"]]
        if all(values):
            summary["straddle"] = sum(values)
    stats = dict(summary, first=min(ts, default=None), last=end, fresh=fresh)
    frows = []
    for k in futures:
        i = cat[k]
        frows.append(dict(key=k, sym=i["sym"], expiry=i["expiry"], mult=i["mult"], q=b.getq(k) or {}))
    basket = strategy(b, worker.legs, lookup, u, now)
    return dict(
        exchange=ex,
        root=root,
        roots=groupkeys,
        expiry=expiry,
        expiries=exp,
        spot=spotPrice,
        future=qf.get("p"),
        underlying=u,
        atm=atm,
        futures=frows,
        stats=stats,
        rows=rows,
        basket=basket,
        saved=sorted(worker.saved),
        draftId=worker.draft_id,
        strategyIds=worker.strategy_ids.copy(),
        savedKeys={name: [leg["key"] for leg in legs] for name, legs in worker.saved.items()},
        rf=b.s["rf"],
        connected=bool(worker.angel.headers),
        source=next((match(k).get("source") for k in keys if match(k)), None),
        options=worker.optionCount,
        futureCount=worker.futureCount,
    )


def change_basket(w, r):
    b = w.book
    action = r["action"]
    name = str(r.get("name") or "Custom basket").strip()[:60]
    if not name:
        raise Problem("Enter a strategy name.")
    saved = w.saved.copy()
    legs = copy.deepcopy(w.legs)
    if action == "append":
        k = r["key"]
        i = b.info(k)
        legs.append(dict(key=k, side=r["side"], qty=r.get("qty", i["step"])))
    elif action == "set":
        legs = r["legs"]
    elif action == "remove":
        legs = [leg for leg in legs if leg["key"] != r["key"]]
    elif action == "save":
        if not legs:
            raise Problem("Build a basket first.")
        if name in saved:
            raise Problem("This name is taken. Choose another name.")
        saved[name] = legs
    elif action == "load":
        if name not in saved:
            raise Problem("Saved basket no longer exists.")
        legs = saved[name]
    elif action == "delete":
        saved.pop(name, None)
    elif action == "execute":
        if r.get("legs") != legs:
            raise Problem("Basket changed. Review the new quantities first.")
        result = execute(b, legs, name)
        legs = []
    else:
        raise Problem("Unknown basket action.")
    if legs and action != "remove":
        legs = normalize_legs(b, legs)
    draft = w.draft_id
    ids = w.strategy_ids.copy()
    with b.db:
        if action == "save":
            if draft in ids.values():
                new_id = "strategy:" + uuid.uuid4().hex
                b.copy_note(draft, new_id, name)
                draft = new_id
            ids[name] = draft
            b.db.execute("UPDATE notes SET label=? WHERE id=?", (name, draft))
        elif action == "load":
            draft = ids[name]
        elif action == "delete":
            ids.pop(name, None)
        elif action == "execute":
            b.copy_note(draft, "basket:" + result["basket"], name + " · #" + result["basket"])
        if not legs or (action == "set" and r.get("newStrategy")):
            draft = "strategy:" + uuid.uuid4().hex
        elif action in ("append", "remove", "set") and draft in ids.values() and legs != w.legs:
            new_id = "strategy:" + uuid.uuid4().hex
            b.copy_note(draft, new_id, "Custom basket")
            draft = new_id
        b.write("draftId", draft)
        b.write("strategyIds", ids)
        b.write("saved", saved)
        b.write("legs", legs)
    w.draft_id, w.strategy_ids = draft, ids
    w.saved, w.legs = saved, legs
    return result if action == "execute" else legs


def fo_snapshot(raw, cat, exchange="NFO"):
    """Cross-check token, root, type, expiry and strike before using a closing reference."""
    if raw.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            info = next(z for z in z.infolist() if z.filename.lower().endswith(".csv"))
            if info.file_size > 70_000_000:
                raise Problem("Unexpected file size.")
            raw = z.read(info)
    ids = {
        (i["root"], i["expiry"], i["strike"] if i["form"] == "Option" else None, i.get("cp")): i
        for i in cat.values()
        if i["ex"] == exchange and i["form"] in ("Option", "Future")
    }
    out = {}
    times = {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        try:
            cp = r["OptnTp"].strip() or None
            exp = r.get("FininstrmActlXpryDt") or r["XpryDt"]
            i = ids.get((r["TckrSymb"].strip(), exp.strip(), pos(r["StrkPric"]) if cp else None, cp))
            if not i or i["token"] != r["FinInstrmId"].strip():
                continue
            d = r["TradDt"]
            if d not in times:
                times[d] = int(
                    datetime.fromisoformat(d).replace(tzinfo=IST, hour=15, minute=30).timestamp()
                )
            price = pos(r["ClsPric"])

            def field(k):
                v = float(r[k])
                return v if math.isfinite(v) else None

            if price:
                out[i["id"]] = dict(
                    p=price,
                    ts=times[d],
                    seen=0,
                    prev=pos(r["PrvsClsgPric"]),
                    high=pos(r["HghPric"]),
                    low=pos(r["LwPric"]),
                    oi=field("OpnIntrst"),
                    oiChange=field("ChngInOpnIntrst"),
                    volume=field("TtlTradgVol") * float(r["NewBrdLotQty"]),
                    underlying=pos(r["UndrlygPric"]),
                    reference=True,
                    source=r["Src"] + " close",
                )
        except (TypeError, ValueError, KeyError):
            continue
    return out


def contract_close(i):
    hr, mn = {"CDS": (12, 30), "MCX": (23, 30), "NCO": (23, 30), "NCDEX": (17, 0)}.get(i["ex"], (15, 30))
    return datetime.fromisoformat(i["expiry"]).replace(tzinfo=IST, hour=hr, minute=mn).timestamp()


def hedge_keys(w, i):
    if i["form"] != "Option":
        return []
    g = w.idx.get((i["ex"], i["root"]), {})
    keys = [] if i["ex"] in ("NCO", "MCX", "NCDEX") else [g.get("spot")]
    keys.append(next((k for k in g.get("futures", []) if w.book.cat[k]["expiry"] >= i["expiry"]), None))
    return [k for k in keys if k]


def holding_models(w, now):
    b = w.book
    models = {}
    for k, position in b.s["positions"].items():
        i = position["instrument"]
        if i["form"] not in ("Option", "Future") or not i.get("expiry"):
            continue
        q = b.getq(k) or {}
        end = contract_close(i)
        forward = i["ex"] in ("MCX", "NCO", "NCDEX")
        u = q.get("underlying")
        ts = q.get("ts") if u else None
        label = "Exchange reference" if u else "Manual input"
        if i["form"] == "Future":
            u, ts, label = q.get("p"), q.get("ts"), "Futures mark"
        else:
            candidates = [(key, b.getq(key)) for key in hedge_keys(w, i) if b.getq(key)]
            # Prefer current spot, then an exchange reference, then a futures proxy.
            for key, ref in candidates:
                proxy = b.cat[key]["form"] == "Future"
                if u and (ts > ref["ts"] or (proxy and ts == ref["ts"])):
                    continue
                if proxy and u and abs(ts - ref["ts"]) < 60:
                    continue
                u, ts, forward = ref["p"], ref["ts"], proxy
                label = b.cat[key]["sym"]
        iv = None
        if (
            i["form"] == "Option"
            and u
            and q.get("ts")
            and abs(ts - q["ts"]) <= 300
            and i.get("cp") in ("CE", "PE")
        ):
            implied = greeks(
                q["p"], u, i["strike"], (end - q["ts"]) / 31536000, b.s["rf"] / 100, i["cp"], forward
            )
            iv = implied["iv"] if implied else None
        models[k] = dict(
            underlying=u,
            ts=ts,
            label=label,
            forward=forward,
            iv=iv,
            days=max(0, (end - now) / 86400),
            mark=q.get("p"),
            markTime=q.get("ts"),
        )
    return models
