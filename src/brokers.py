"""Read-only Alpaca IEX data. No trading hosts or orders."""

import re
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta

from markets import ALPACA, Problem, CredentialsRejected, get, pos, quote

FIELDS = {
    ALPACA: ("alpacakeyid", "alpacasecretkey"),
}
STOCKS = "https://data.alpaca.markets/v2/stocks/"
IEX_STREAM = "wss://stream.data.alpaca.markets/v2/iex"


@dataclass(frozen=True, repr=False)
class Session:
    name: str
    identity: str
    secret: str

    def headers(self):
        return {"APCA-API-KEY-ID": self.identity, "APCA-API-SECRET-KEY": self.secret}

    def supports(self, i):
        return i["src"] == self.name == ALPACA


def authenticate(name, values):
    if name != ALPACA:
        raise Problem("Unknown broker.")
    identity, secret = values
    if not re.fullmatch(r"[A-Za-z0-9_-]{5,96}", identity) or not re.fullmatch(
        r"[A-Za-z0-9._~+/=-]{6,256}", secret
    ):
        raise CredentialsRejected("Check both fields for " + name + ".")
    session = Session(name, identity, secret)
    response = get(STOCKS + "snapshots?symbols=SPY&feed=iex", headers=session.headers())
    if not isinstance(response.get("SPY"), dict):
        raise Problem("Alpaca returned no IEX snapshot.")
    return session


def timestamp(stamp):
    # Mac Python 3.9 only accepts 3 or 6 fractional digits. Alpaca can send nanoseconds.
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z", stamp)
    if not match:
        raise ValueError("Invalid broker timestamp")
    dt = datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc)
    return int(dt.timestamp()) * 1_000_000_000 + int((match[2] or "").ljust(9, "0"))


def midpoint(source, stamp, bid, ask, stream, **fields):
    bid, ask = pos(bid), pos(ask)
    if not bid or not ask or bid > ask:
        return None
    ns = timestamp(stamp)
    q = quote((bid + ask) / 2, ns // 1_000_000_000, source=source, bid=bid, ask=ask, **fields)
    q.update(millis=ns // 1_000_000, subMillis=ns % 1_000_000, stream=stream)
    return q


def stock_quote(r, snapshot=None):
    data = snapshot or {}
    day = data.get("dailyBar") or {}
    prev = data.get("prevDailyBar") or {}
    return midpoint(
        ALPACA,
        r["t"],
        r["bp"],
        r["ap"],
        snapshot is None,
        prev=prev.get("c"),
        volume=day.get("v"),
        high=day.get("h"),
        low=day.get("l"),
    )


def snapshots(session, items):
    ids = {i["sym"]: i["id"] for i in items if session.supports(i)}
    if not ids:
        return {}
    result = {}
    params = urllib.parse.urlencode(dict(symbols=",".join(ids), feed="iex"))
    obj = get(STOCKS + "snapshots?" + params, headers=session.headers())
    for sym, snap in obj.items():
        if sym not in ids or not snap:
            continue
        r = snap.get("latestQuote")
        q = stock_quote(r, snap) if r else None
        if q:
            result[ids[sym]] = q
        elif snap.get("latestTrade"):
            trade = snap["latestTrade"]
            result[ids[sym]] = quote(
                trade["p"], timestamp(trade["t"]) // 10**9, source=ALPACA, reference=True
            )
    return result


def candles(session, i, sec):
    if not session.supports(i):
        raise Problem("Instrument unavailable for this broker.")
    symbol = i["sym"]
    tf = {60: "1Min", 300: "5Min", 900: "15Min", 3600: "1Hour", 86400: "1Day"}[sec]
    start = datetime.now(timezone.utc) - timedelta(
        days={60: 8, 300: 16, 900: 35, 3600: 110, 86400: 540}[sec]
    )
    params = urllib.parse.urlencode(
        dict(
            timeframe=tf,
            feed="iex",
            sort="desc",
            limit=300,
            start=start.date().isoformat(),
            adjustment="raw",
        )
    )
    obj = get(
        STOCKS + urllib.parse.quote(symbol, safe="") + "/bars?" + params, headers=session.headers()
    )
    if obj.get("symbol") != symbol:
        raise Problem("Alpaca returned a different ticker.")
    bars = obj.get("bars") or []
    return sorted(
        [[timestamp(r["t"]) // 10**9, *[float(r[k]) for k in ("o", "h", "l", "c", "v")]] for r in bars]
    )
