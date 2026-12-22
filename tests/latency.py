"""Public feed smoke test. Measures socket receipt -> decoded local IPC, before WebKit."""

from collections import Counter
import json
from math import ceil
from pathlib import Path
import select
from statistics import median
import subprocess
import tempfile
import time

root = Path(__file__).resolve().parents[1]
worker = root / "Paperdesk.app/Contents/Resources/worker.py"


def request(op, **kw):
    body = dict(id=1, body=dict(op=op, **kw))
    child.stdin.write((json.dumps(body) + "\n").encode())
    child.stdin.flush()
    if not select.select([child.stdout], [], [], 30)[0]:
        raise TimeoutError(op)
    response = json.loads(child.stdout.readline())
    if "result" not in response:
        raise RuntimeError(response.get("error", "Worker failed"))
    return response["result"]


with tempfile.TemporaryDirectory() as home:
    child = subprocess.Popen(
        ["/usr/bin/python3", "-EsBu", str(worker), home], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    try:
        request("watchlist", action="switch", index=6)
        state = request("state", tab="terminal")
        rev = state["revision"]
        sizes, delays = [], []
        sources = Counter()
        end = time.monotonic() + 18
        while time.monotonic() < end:
            data = request("live", after=rev, tab="terminal", view=state["view"])
            now = time.time() * 1000
            rev = data["revision"]
            for item in data["items"].values():
                q = item.get("quote")
                if q and q.get("stream"):
                    assert q["source"] == item["src"]
                    if item["src"] == "Kraken":
                        assert 0 < q["bid"] <= q["p"] <= q["ask"]
                    sources[item["src"]] += 1
                    delays.append(now - q["receivedMs"])
            if data["items"]:
                sizes.append(len(json.dumps(data)))
        print("Streamed updates", dict(sources))
        if delays:
            print(
                "Local IPC ms, median %.1f p95 %.1f"
                % (median(delays), sorted(delays)[ceil(0.95 * len(delays)) - 1])
            )
            print("JSON bytes, median delta %d, full %d" % (median(sizes), len(json.dumps(state))))
        assert sources["Kraken"] and sources["Coinbase"]
        candles = request("chart", key="KFX:EUR/USD", sec=900)
        assert len(candles) > 25 and candles[-1][0] > candles[-2][0] and len(candles[-1]) == 6
        print("Kraken 15m candles", len(candles))
    finally:
        child.stdin.close()
        child.wait(timeout=10)
