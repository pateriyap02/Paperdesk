"""User-priced INR assets. These never enter a quote, subscription or order route."""

import time
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation

from markets import Problem, current

FORMS = {"FD": "Fixed deposit", "Bond": "Bond", "Other": "Custom"}
PERIODS = {"Simple": 0, "Annually": 1, "Half-yearly": 2, "Quarterly": 4, "Monthly": 12, "Daily": 365}


def number(value, label, low=0, high=1e12, places=8):
    try:
        amount = Decimal(str(value))
        if (
            amount.is_finite()
            and Decimal(str(low)) <= amount <= Decimal(str(high))
            and amount.as_tuple().exponent >= -places
        ):
            return float(amount)
    except (ValueError, InvalidOperation):
        pass
    raise Problem(f"{label} must be between {low:g} and {high:g} with up to {places} decimal places.")


def label(value, title, limit):
    if isinstance(value, str) and 0 < len(value.strip()) <= limit and value.strip().isprintable():
        return value.strip()
    raise Problem(f"Enter {title} using 1–{limit} characters.")


def day(value):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise Problem("Enter a valid date.") from None


def normalise(r, today, old):
    kind = r.get("kind")
    if kind not in FORMS or (old and kind != old["kind"]):
        raise Problem("Choose a valid instrument type.")
    start = day(r.get("start"))
    if start > today:
        raise Problem("The start date cannot be in the future.")
    fd = kind == "FD"
    qty = 1 if fd else number(r.get("qty"), "Units", 1e-8, 1e9)
    cost = number(
        r.get("cost"), "Principal" if fd else "Unit cost", 0.01 if fd else 0, places=2 if fd else 8
    )
    if old.get("partial") and (
        qty != old["qty"] or cost != old["cost"] or start.isoformat() != old["start"]
    ):
        raise Problem("Cost, remaining units and start date are locked after a partial sale.")
    data = dict(
        kind=kind,
        name=label(r.get("name"), "a name", 72),
        start=start.isoformat(),
        qty=qty,
        cost=cost,
        income=old.get("income", 0),
        partial=old.get("partial", False),
    )
    if not fd:
        data["mark"] = number(r.get("mark"), "Current unit value")
    if kind == "Other":
        data["category"] = label(r.get("category"), "a category", 32)
    else:
        end = day(r.get("maturity"))
        if not start < end or (end - start).days > 36600:
            raise Problem("Maturity must be after the start and within 100 years.")
        data.update(maturity=end.isoformat(), rate=number(r.get("rate"), "Annual rate", 0, 100, 5))
        if fd:
            if r.get("frequency") not in PERIODS:
                raise Problem("Choose an interest calculation.")
            data["frequency"] = r["frequency"]
        else:
            data["face"] = number(r.get("face"), "Face value", 0.01)
    if max(cost, data.get("mark", 0), data.get("face", 0)) * qty > 1e12:
        raise Problem("The total amount exceeds the paper account limit.")
    return data


def deposit(a, days):
    """Illustrative ACT/365 with fractional compounding periods, before tax."""
    periods = PERIODS[a["frequency"]]
    rate = a["rate"] / 100
    factor = (1 + rate / periods) ** (periods * days / 365) if periods else 1 + rate * days / 365
    value = round(a["cost"] * factor, 2)
    if value > 1e12:
        raise Problem("Projected deposit value exceeds the paper account limit.")
    return value


def valuation(key, a, today):
    kind, qty = a["kind"], a["qty"]
    asset = {"FD": "Fixed deposits", "Bond": "Bonds"}.get(kind, a.get("category"))
    price = a.get("mark")
    remaining = duration = maturity_value = annual = None
    if kind != "Other":
        end = day(a["maturity"])
        remaining = (end - today).days
        duration = (end - day(a["start"])).days
        if kind == "FD":
            maturity_value = deposit(a, duration)
            price = deposit(a, max(0, duration - max(0, remaining)))
        else:
            maturity_value = a["face"] * qty
            annual = maturity_value * a["rate"] / 100
    # A bond carries its last manual price until the user confirms redemption.
    value = qty * price
    basis = qty * a["cost"]
    return dict(
        key=key,
        manual=True,
        sym=a["name"],
        asset=asset,
        form=FORMS[kind],
        ex=kind,
        ccy="INR",
        qty=qty,
        avg=a["cost"],
        price=price,
        value=value,
        used=value,
        pnl=value - basis,
        mult=1,
        reason="",
        ts=a["marked"],
        positionId="position:" + key,
        due=remaining is not None and remaining <= 0,
        remaining=remaining,
        duration=duration,
        maturityValue=maturity_value,
        annualCoupon=annual,
    )


def holdings(book, now):
    # Reuse daily valuations on the live path. Edits always replace the mapping.
    entries = book.s.get("manual")
    if not entries:
        return ()
    today = current(now).date()
    cache = getattr(book, "manual_cache", None)
    if not cache or cache[0] is not entries or cache[1] != today:
        cache = book.manual_cache = (
            entries,
            today,
            tuple(valuation(k, a, today) for k, a in entries.items()),
        )
    return cache[2]


def transact(book, r, now=None):
    """Preview and commit share the same calculation under the worker ledger lock."""
    now = time.time() if now is None else now
    today = current(now).date()
    s = book.s
    entries = s.get("manual", {})
    action = r.get("action")
    key = r.get("key")
    if action == "add":
        if key:
            raise Problem("This holding already exists.")
        key = "MANUAL:" + uuid.uuid4().hex
        old = {}
    else:
        old = entries.get(key)
        if not old or r.get("version") != old["version"]:
            raise Problem("This holding changed. Reopen it to continue.")
    prior = valuation(key, old, today) if old else None
    realized = cash = 0
    a = dict(old)
    if action in ("add", "edit"):
        a = normalise(r, today, old)
        a["marked"] = (
            int(now) if not old or a["kind"] == "FD" or a["mark"] != old["mark"] else old["marked"]
        )
        cash = (old["cost"] * old["qty"] if old else 0) - a["cost"] * a["qty"]
        event = "Added" if not old else "Updated"
    elif action == "income" and old["kind"] != "FD":
        realized = cash = number(r.get("amount"), "Cash received", 0.01, places=2)
        a["income"] += cash
        event = "Coupon" if old["kind"] == "Bond" else "Income"
    elif action == "sell":
        sold = number(r.get("sold"), "Units to exit", 1e-8, old["qty"])
        if old["kind"] == "FD" and sold != 1:
            raise Problem("Redeem the whole deposit.")
        cash = number(r.get("amount"), "Net proceeds", places=2)
        realized = cash - sold * old["cost"]
        left = float(Decimal(str(old["qty"])) - Decimal(str(sold)))
        if left:
            a.update(qty=left, partial=True)
        else:
            a = None
        event = (
            "Partial sale" if left else ("Redeemed" if old["kind"] == "FD" or prior["due"] else "Sold")
        )
    elif action == "void" and not old["income"] and not old["partial"]:
        cash = old["cost"] * old["qty"]
        event = "Reversed"
        a = None
    else:
        raise Problem("This action is unavailable for the selected holding.")
    if a:
        a.update(updated=int(now), version=old.get("version", 0) + 1)
    row = valuation(key, a, today) if a else None
    before = book.values(now)
    free = before["free"] + cash
    if cash < 0 and free < -0.000001:
        raise Problem("Insufficient available paper cash for this purchase.")
    delta = realized + (row["pnl"] if row else 0) - (prior["pnl"] if prior else 0)
    result = dict(
        key=key,
        row=row,
        free=free,
        cash=cash,
        realized=realized,
        nav=before["nav"] + delta,
        delta=delta,
        event=event,
    )
    if r.get("preview"):
        return result
    updated = dict(entries)
    if a:
        updated[key] = a
    else:
        del updated[key]
    detail = a or old
    log = book.read("manualEvents") or []
    log.append(
        dict(
            time=int(now),
            event=event,
            key=key,
            name=detail["name"],
            kind=detail["kind"],
            category=(row or prior)["asset"],
            units=sold if action == "sell" else detail["qty"],
            cost=detail["cost"],
            mark=(row or prior)["price"],
            exitPrice=cash / sold if action == "sell" else None,
            cash=cash,
            realized=realized,
            remainingUnits=a["qty"] if a else 0,
            value=row["value"] if row else 0,
            start=detail["start"],
            maturity=detail.get("maturity"),
            rate=detail.get("rate"),
            frequency=detail.get("frequency"),
            face=detail.get("face"),
        )
    )
    previous_save = book.lastsave
    try:
        with book.db:
            book.s = dict(s, manual=updated, manualActivity=True, realized=s["realized"] + realized)
            book.write("manualEvents", log)
            book.save()
            book.snapshot(now)
    except Exception:
        book.s = s
        book.lastsave = previous_save
        raise
    return result
