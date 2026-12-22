"""Public FX integration check using an isolated ledger and no user credentials."""

from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "Paperdesk.app/Contents/Resources"
sys.path.insert(0, str(DIST))
from worker import Worker
from markets import DERIV, DERIV_PAIRS, METALS, datekey

with tempfile.TemporaryDirectory() as d:
    w = Worker(DIST, Path(d))
    w.book.fx = dict(rate=85, date=datekey())
    w.handle(dict(op="watchlist", action="switch", index=4))
    w.thread(w.fx_feed.run)
    keys = ["TD:" + s for s in DERIV_PAIRS]
    now = time.monotonic()
    while time.monotonic() - now < 20:
        state = w.handle(dict(op="state", tab="terminal"))
        if all(
            state["items"].get(k, {}).get("quote", {}).get("prev")
            if state["items"].get(k, {}).get("quote")
            else False
            for k in keys
        ):
            break
        time.sleep(0.25)
    print("FX stream status", state["streams"].get(DERIV))
    for k in keys:
        item = state["items"][k]
        q = item["quote"]
        assert q and q["source"] == DERIV and q["stream"] and 0 < q["bid"] <= q["p"] <= q["ask"]
        print(
            item["sym"],
            "tick age (s)",
            round(time.time() - q["ts"], 1),
            "has daily comparison",
            bool(q.get("prev")),
            item["reason"],
        )
        assert not item["reason"]
    assert state["items"]["TD:USD/INR"]["reason"] == "View only"
    delta = w.handle(dict(op="live", tab="terminal", after=state["revision"], view=state["view"]))
    if not delta["items"]:
        delta = w.handle(dict(op="live", tab="terminal", after=delta["revision"], view=state["view"]))
    assert any(k in delta["items"] for k in keys)
    for sec in (60, 300, 900, 3600, 86400):
        bars = w.chart("TD:NZD/USD", sec)
        assert len(bars) > 20 and bars[-1][0] > bars[-2][0]
        print("NZD/USD", sec, "seconds", len(bars), "candles")
        time.sleep(0.5)
    for sym in [*METALS, "USD/JPY", "EUR/GBP"]:
        key = "TD:" + sym
        i = w.book.info(key)
        q = w.book.getq(key)
        assert q and q["bid"] <= q["p"] <= q["ask"] and not w.book.ready(i, time.time()), sym
        bars = w.chart(key, 900)
        print(sym, "15m history", len(bars))
        assert len(bars) > 20
        time.sleep(0.55)
    assert not w.book.pending and not state["fills"]
    print("Public FX stream, deltas, reference protection and charts passed")
    w.book.db.close()
    w.lockfile.close()
