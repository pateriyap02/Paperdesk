"""Isolated public data integration test. Does not use the user's ledger or credentials."""

from pathlib import Path
import tempfile
import time
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))
from worker import Worker
from markets import DEFAULT

with tempfile.TemporaryDirectory() as folder:
    app = Worker(root / "resources", Path(folder))
    app.start()
    bars = app.chart(DEFAULT, 900)
    assert len(bars) > 20
    for _ in range(50):
        s = app.handle(dict(op="state", tab="terminal"))
        if not s["items"][DEFAULT]["reason"]:
            break
        time.sleep(0.5)
    print(len(bars), "candles", s["fx"], s["items"][DEFAULT], s["problems"])
    assert not s["items"][DEFAULT]["reason"]
    for side in ["Buy", "Sell"]:
        order = app.handle(dict(op="place", key=DEFAULT, kind="Market", qty=0.001, side=side))
        print(order)
        assert order["status"] == "Filled"
    report = app.handle(dict(op="state", tab="analytics"))
    assert report["stats"]["closed"] == 1 and not report["account"]["rows"]
    print("Public price and isolated order tests passed")
