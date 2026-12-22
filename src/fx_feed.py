"""Unauthenticated FX and metals prices and chart history on Deriv's public data channel."""

import json
import time
import threading
from concurrent.futures import Future, TimeoutError
from itertools import count

from markets import DERIV, DERIV_SYMBOLS, Problem, quote, pos
from streaming import client

PUBLIC_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
CODES = {"frx" + pair.replace("/", ""): "TD:" + pair for pair in DERIV_SYMBOLS}


def history_request(code, sec, limit, request):
    if code not in CODES or sec not in (60, 300, 900, 3600, 86400):
        raise Problem("Unsupported market chart.")
    return dict(
        ticks_history=code, end="latest", style="candles", count=limit, granularity=sec, req_id=request
    )


def read_bars(packet, code, sec):
    echo = packet.get("echo_req") or {}
    if echo.get("ticks_history") != code or echo.get("granularity") != sec or code not in CODES:
        raise Problem("market history response did not match the request.")
    rows = []
    for bar in packet.get("candles") or []:
        t = int(bar["epoch"])
        o, h, l, c = (pos(bar[k]) for k in ("open", "high", "low", "close"))
        if (
            not all((o, h, l, c))
            or not l <= min(o, c) <= max(o, c) <= h
            or t > time.time() + 5
            or t <= 0
            or (rows and rows[-1][0] >= t)
        ):
            raise Problem("Invalid FX candle.")
        # The public API has no traded volume for spot FX.
        rows.append([t, o, h, l, c, None])
    if not rows:
        raise Problem("No market history available for this interval.")
    return rows


def tick_price(tick, daily):
    bid, ask = pos(tick.get("bid")), pos(tick.get("ask"))
    if not bid or not ask or bid > ask:
        return None
    p = (bid + ask) / 2
    t = int(tick["epoch"])
    q = quote(p, t, bid=bid, ask=ask, source=DERIV)
    q["stream"] = True
    if daily and daily[-1][0] <= t < daily[-1][0] + 86400:
        bar = daily[-1]
        bar[2] = max(bar[2], p)
        bar[3] = min(bar[3], p)
        q.update(high=bar[2], low=bar[3], prev=daily[-2][4] if len(daily) > 1 else None)
    return q


class FxFeed:
    def __init__(self, w):
        self.w = w
        self.lock = threading.Lock()
        self.socket = None
        self.pending = {}
        self.ids = count(100)
        self.daily = {}

    def bars(self, i, sec):
        code = "frx" + i["sym"].replace("/", "")
        request = next(self.ids)
        payload = history_request(code, sec, 300, request)
        future = Future()
        with self.lock:
            ws = self.socket
            if not ws:
                raise Problem("Waiting for the FX stream.")
            self.pending[request] = future
        try:
            ws.send(json.dumps(payload))
            packet = future.result(timeout=10)
            return read_bars(packet, code, sec)
        except TimeoutError:
            raise Problem("market chart timed out. Retry shortly.") from None
        finally:
            with self.lock:
                self.pending.pop(request, None)

    def disconnect(self):
        with self.lock:
            self.socket = None
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(Problem("FX stream disconnected. Retry shortly."))
            self.pending.clear()
        with self.w.lock:
            self.w.book.connected.discard(DERIV)
            for key in CODES.values():
                q = self.w.book.prices.get(key)
                if q and q.get("source") == DERIV:
                    self.w.book.prices[key] = dict(q, seen=0, stream=False)
            self.w.publish(CODES.values())
            self.w.streams[DERIV] = dict(status="Reconnecting")

    def listen(self, ws, lib):
        w = self.w
        self.daily.clear()
        for j, code in enumerate(CODES, 1):
            ws.send(json.dumps(dict(ticks=code, subscribe=1, req_id=j)))
        with self.lock:
            self.socket = ws
        seen = set()
        status = dict(status="Subscribed", count=0)
        w.streams[DERIV] = status
        last = ping = time.monotonic()
        day = None
        while True:
            now = time.monotonic()
            if now - last > 40:
                raise ConnectionError()
            if now - ping >= 20:
                ws.send('{"ping":1}')
                ping = now
            today = int(time.time()) // 86400
            if day != today:
                for j, code in enumerate(CODES, 50):
                    ws.send(json.dumps(history_request(code, 86400, 3, j)))
                day = today
            try:
                frame = ws.recv()
            except lib.WebSocketTimeoutException:
                continue
            received = time.time()
            if not frame:
                break
            last = time.monotonic()
            msg = json.loads(frame)
            request = msg.get("req_id")
            if isinstance(request, int) and request >= 100:
                with self.lock:
                    future = self.pending.get(request)
                    if future and not future.done():
                        future.set_result(msg)
                continue
            if msg.get("error"):
                if request in range(1, len(CODES) + 1):
                    if not seen and request == len(CODES):
                        raise ConnectionError()
                    status["unavailable"] = status.get("unavailable", 0) + 1
                continue
            if msg.get("msg_type") == "candles":
                code = msg["echo_req"].get("ticks_history")
                try:
                    self.daily[code] = read_bars(msg, code, 86400)
                except (Problem, ValueError, TypeError, KeyError):
                    pass
                continue
            if msg.get("msg_type") != "tick":
                continue
            tick = msg["tick"]
            code = tick.get("symbol")
            if code not in CODES or (msg.get("echo_req") or {}).get("ticks", code) != code:
                continue
            key = CODES[code]
            with w.lock:
                stamp = int(tick["epoch"])
                if stamp > received + 5 or stamp < w.book.prices.get(key, {}).get("ts", 0):
                    continue
                q = tick_price(tick, self.daily.get(code))
                if q:
                    seen.add(code)
                    w.book.connected.add(DERIV)
                    status.update(status="Streaming", count=len(seen), last=int(received))
                w.ingest({key: q}, received)

    def run(self):
        delay = 2
        while True:
            ws = None
            started = time.monotonic()
            try:
                lib = client()
                self.w.streams[DERIV] = dict(status="Connecting")
                ws = lib.create_connection(
                    PUBLIC_URL,
                    timeout=9,
                    suppress_origin=True,
                    enable_multithread=True,
                    redirect_limit=0,
                )
                if ws.status != 101:
                    raise ConnectionError()
                ws.settimeout(1)
                self.listen(ws, lib)
            except Exception:
                pass
            finally:
                self.disconnect()
                if ws:
                    try:
                        ws.close(timeout=1)
                    except Exception:
                        pass
            if time.monotonic() - started > 45:
                delay = 2
            time.sleep(delay)
            delay = min(60, delay * 2)
