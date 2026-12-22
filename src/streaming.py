"""Read-only quote streams. REST independently supplies snapshots and gap coverage."""

import json
import struct
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from markets import ALPACA, datekey, pos, quote, Problem
from brokers import IEX_STREAM, stock_quote

WHEEL = "websocket_client-1.9.0-py3-none-any.whl"
URLS = {
    "Angel One": "wss://smartapisocket.angelone.in/smart-stream",
    "Coinbase": "wss://ws-feed.exchange.coinbase.com",
    "Kraken": "wss://ws.kraken.com/v2",
    ALPACA: IEX_STREAM,
}
SEGMENTS = {"NSE": 1, "NFO": 2, "BSE": 3, "BFO": 4, "MCX": 5, "CDS": 13}


def client():
    folder = Path(__file__).resolve().parent
    wheel = folder / WHEEL
    if not wheel.exists():
        wheel = folder.parent / "resources" / WHEEL
    if str(wheel) not in sys.path:
        sys.path.insert(0, str(wheel))
    import websocket

    return websocket


def coin_tick(r, subscriptions):
    symbol = r.get("product_id")
    if r.get("type") != "ticker" or symbol not in subscriptions:
        return
    stamp = datetime.fromisoformat(r["time"].replace("Z", "+00:00")).timestamp()
    q = quote(
        r["price"],
        stamp,
        bid=r.get("best_bid"),
        ask=r.get("best_ask"),
        volume=r.get("volume_24h"),
        prev=r.get("open_24h"),
        high=r.get("high_24h"),
        low=r.get("low_24h"),
        source="Coinbase",
    )
    q.update(stream=True, millis=int(stamp * 1000))
    return subscriptions[symbol], q


def kraken_tick(r, subscriptions):
    sym = r.get("symbol")
    bid, ask = pos(r.get("bid")), pos(r.get("ask"))
    if sym not in subscriptions or not bid or not ask or bid > ask:
        return
    stamp = datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")).timestamp()
    last = pos(r.get("last"))
    prev = last - float(r["change"]) if last and r.get("change") is not None else None
    q = quote(
        (bid + ask) / 2,
        stamp,
        bid=bid,
        ask=ask,
        prev=prev,
        volume=r.get("volume"),
        high=r.get("high"),
        low=r.get("low"),
        source="Kraken",
    )
    q.update(stream=True, millis=int(stamp * 1000))
    return subscriptions[sym], q


def angel_tick(data, subscriptions):
    # SmartAPI V2 SNAP_QUOTE packets use little endian integers and 20-byte depth entries.
    if len(data) < 347 or data[0] != 3:
        return
    seg = data[1]
    token = data[2:27].split(b"\0", 1)[0].decode("ascii").strip()
    key = subscriptions.get((seg, token))
    if not key:
        return
    divisor = 10_000_000 if seg == 13 else 100

    def integer(at):
        return struct.unpack_from("<q", data, at)[0]

    def price(at):
        return integer(at) / divisor

    stamp = integer(35)
    if stamp > 1000 * (time.time() + 5) or stamp < 1_000_000_000_000:
        return
    bids, asks = [], []
    for at in range(147, 347, 20):
        side, size, value = struct.unpack_from("<Hqq", data, at)
        if size > 0 and value > 0 and side in (0, 1):
            (bids if side == 1 else asks).append(value / divisor)
    q = quote(
        price(43),
        stamp / 1000,
        prev=price(115),
        high=price(99),
        low=price(107),
        volume=integer(67),
        oi=integer(131) if seg in (2, 4, 5, 13) else None,
        bid=max(bids, default=None),
        ask=min(asks, default=None),
        source="Angel One",
    )
    q.update(stream=True, millis=stamp)
    return key, q


def wanted(w, source):
    with w.lock:
        b = w.book
        keys = [
            b.s["selected"],
            *(r["key"] for r in b.pending.values()),
            *b.s["positions"],
            *getattr(w, "hedges", list)(),
            *(r["key"] for r in w.legs),
            *b.keys(),
        ]
        if time.time() < w.chainUntil:
            keys.extend(w.chainKeys)
        for listing in b.s["watchlists"]:
            keys.extend(listing["keys"])
        wanted = {}
        today = datekey()
        for k in dict.fromkeys(keys):
            if source == ALPACA and k.startswith("TD:") and "/" not in k:
                wanted[b.info(k)["sym"]] = k
                if len(wanted) >= 30:
                    break
                continue
            i = b.cat.get(k)
            if not i or i["src"] != source or (i.get("expiry") and i["expiry"] < today):
                continue
            if source == "Coinbase":
                wanted[k[5:]] = k
                if len(wanted) >= 100:
                    break
            elif source == "Kraken":
                wanted[i["sym"]] = k
            elif i["ex"] in SEGMENTS:
                wanted.setdefault((SEGMENTS[i["ex"]], i["token"]), k)
                if len(wanted) >= 950:
                    break
        return wanted


def change(ws, source, keys, subscribe):
    if not keys:
        return
    action = "subscribe" if subscribe else "unsubscribe"
    if source == "Kraken":
        params = dict(channel="ticker", symbol=sorted(keys), event_trigger="bbo")
        ws.send(json.dumps(dict(method=action, params=params)))
    elif source == ALPACA:
        ws.send(json.dumps(dict(action=action, quotes=sorted(keys))))
    elif source == "Coinbase":
        ws.send(
            json.dumps(
                dict(
                    type=action,
                    product_ids=sorted(keys),
                    channels=["ticker", "heartbeat"],
                )
            )
        )
    else:
        groups = defaultdict(list)
        for seg, token in sorted(keys):
            groups[seg].append(token)
        params = dict(
            mode=3, tokenList=[dict(exchangeType=seg, tokens=ids) for seg, ids in groups.items()]
        )
        ws.send(json.dumps(dict(correlationID="paperdesk", action=int(subscribe), params=params)))


def stream(w, source):
    angel = source == "Angel One"
    us = source == ALPACA
    kraken = source == "Kraken"
    retry = 2

    def current():
        return (not angel or session is w.angel.headers) and (
            not us or session is w.connections.sessions.get(ALPACA)
        )

    while True:
        ws = None
        with w.lock:
            session = w.connections.sessions.get(ALPACA) if us else w.angel.headers if angel else None
            headers = w.angel.stream_headers if angel else session.headers() if us and session else {}
        if (angel and (not session or not headers)) or (us and not session) or not wanted(w, source):
            w.streams[source] = dict(status="Idle")
            time.sleep(0.5)
            continue
        try:
            lib = client()
            w.streams[source] = dict(status="Connecting")
            ws = lib.create_connection(
                URLS[source], timeout=10, header=headers, redirect_limit=0, suppress_origin=True
            )
            if ws.status != 101:
                raise Problem("Feed unavailable")
            if us:
                authenticated = False
                for _ in range(2):
                    messages = json.loads(ws.recv())
                    if any(m.get("T") == "error" for m in messages):
                        raise ConnectionError()
                    if any(m.get("msg") == "authenticated" for m in messages):
                        authenticated = True
                        break
                if not authenticated:
                    raise ConnectionError()
            ws.settimeout(0.15)
            check = 0
            last = ping = time.monotonic()
            subscribed = {}
            status = dict(status="Subscribing", count=0)
            w.streams[source] = status
            while current():
                now = time.monotonic()
                if now - check >= 0.18:
                    fresh = wanted(w, source)
                    if not fresh:
                        break
                    removed = subscribed.keys() - fresh.keys()
                    added = fresh.keys() - subscribed.keys()
                    change(ws, source, removed, False)
                    change(ws, source, added, True)
                    subscribed = fresh
                    if removed or added:
                        status.update(status="Subscribing" if us else "Subscribed", count=len(fresh))
                    check = now
                if angel and now - ping >= 10:
                    ws.send("ping")
                    ping = now
                if us and now - ping >= 15:
                    ws.ping()
                    ping = now
                if now - last > 35:
                    raise Problem("Heartbeat lost")
                try:
                    if us:
                        opcode, frame = ws.recv_data(control_frame=True)
                        if opcode in (lib.ABNF.OPCODE_PONG, lib.ABNF.OPCODE_PING):
                            last = time.monotonic()
                            continue
                        if opcode == lib.ABNF.OPCODE_CLOSE:
                            break
                    else:
                        frame = ws.recv()
                except lib.WebSocketTimeoutException:
                    continue
                received = time.time()
                if not frame:
                    break
                last = time.monotonic()
                if frame in ("pong", b"pong"):
                    retry = 2
                    continue
                try:
                    if us:
                        for msg in json.loads(frame):
                            if msg.get("T") == "error":
                                raise ConnectionError()
                            if msg.get("T") == "subscription":
                                status.update(status="Subscribed", count=len(msg.get("quotes", [])))
                            if msg.get("T") != "q" or msg.get("S") not in subscribed:
                                continue
                            with w.lock:
                                if not current():
                                    break
                                w.ingest({subscribed[msg["S"]]: stock_quote(msg)}, received)
                                status.update(status="Streaming", last=int(received))
                                retry = 2
                        continue
                    if angel and isinstance(frame, bytes):
                        ticks = [angel_tick(frame, subscribed)]
                    else:
                        msg = json.loads(frame)
                        if not isinstance(msg, dict):
                            continue
                        if (
                            msg.get("type") == "error"
                            or msg.get("errorCode")
                            or msg.get("success") is False
                        ):
                            raise ConnectionError()
                        if kraken and msg.get("channel") == "ticker":
                            ticks = [kraken_tick(row, subscribed) for row in msg["data"]]
                        elif source == "Coinbase":
                            ticks = [coin_tick(msg, subscribed)]
                        else:
                            continue
                    updates = {
                        k: q for tick in ticks if tick for k, q in [tick] if q["ts"] <= received + 5
                    }
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    AttributeError,
                    OverflowError,
                    Problem,
                    struct.error,
                ):
                    continue
                if not updates:
                    continue
                with w.lock:
                    if not current():
                        break
                    if kraken:
                        w.book.connected.add(source)
                    w.ingest(updates, received)
                    status.update(status="Streaming", last=int(received))
                retry = 2
        except Exception:
            # Transport exceptions may contain private authentication headers.
            pass
        finally:
            if kraken:
                with w.lock:
                    w.book.connected.discard(source)
                    for k, q in w.book.prices.items():
                        if k.startswith("KFX:"):
                            q["seen"] = 0
            if ws:
                try:
                    ws.close(timeout=1)
                except Exception:
                    pass
        w.streams[source] = dict(status="Reconnecting" if kraken else "Polling · retrying stream")
        if not current() or not wanted(w, source):
            retry = 2
            continue
        time.sleep(retry)
        retry = min(60, 2 * retry)
