"""Public catalogues and market data only. No exchange order routes."""

import base64
import binascii
import csv
import hmac
import gzip
import io
import ipaddress
import json
import math
import re
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from functools import lru_cache

IST = timezone(timedelta(hours=5, minutes=30))
ANGEL = "https://apiconnect.angelone.in/rest/"
MASTER = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
COINS = "https://api.exchange.coinbase.com/products"
ALPACA = "Alpaca"
DERIV = "Deriv"
FX_REFERENCE = "Yahoo Finance"
FX = "https://api.frankfurter.dev/v2/rate/USD/INR"
BENCH = "NSE:Nifty 50"
DEFAULT = "COIN:BTC-USD"
WATCH = [
    DEFAULT,
    "COIN:ETH-USD",
    "COIN:SOL-USD",
    "NSE:RELIANCE-EQ",
    "NSE:HDFCBANK-EQ",
    "NSE:TCS-EQ",
    "NSE:INFY-EQ",
    "NSE:SBIN-EQ",
    "NSE:ICICIBANK-EQ",
    "NSE:NIFTYBEES-EQ",
    BENCH,
]
US = "AAPL MSFT NVDA TSLA AMZN GOOGL META AMD PLTR NFLX AVGO TSM JPM V BRK.B SPY QQQ DIA VOO IWM TLT BND AGG HYG GLD SLV USO VTI VXUS EEM".split()
DERIV_PAIRS = "EUR/USD GBP/USD AUD/USD NZD/USD".split()
DERIV_PAIRS += "USD/JPY USD/CHF USD/CAD EUR/GBP EUR/JPY GBP/JPY AUD/JPY NZD/JPY AUD/CAD AUD/CHF AUD/NZD EUR/AUD EUR/CAD EUR/CHF EUR/NZD GBP/AUD GBP/CAD GBP/CHF GBP/NZD USD/MXN USD/PLN".split()
METALS = {"XAU/USD": "Gold", "XAG/USD": "Silver", "XPT/USD": "Platinum", "XPD/USD": "Palladium"}
WORLD_FUTURES = {
    "CL=F": ("WTI crude", 0.01),
    "BZ=F": ("Brent crude", 0.01),
    "NG=F": ("Natural gas", 0.001),
    "HG=F": ("Copper", 0.0005),
    "GC=F": ("Gold", 0.1),
    "SI=F": ("Silver", 0.005),
}
DERIV_SYMBOLS = DERIV_PAIRS + list(METALS)
PAIRS = DERIV_SYMBOLS + ["USD/INR", "EUR/INR", "GBP/INR"]
KRAKEN_FX = {"EUR/USD": 4, "GBP/USD": 4, "AUD/USD": 7}
# INR P&L for a one-point move in one contract, not the physical delivery unit.
POINTS = dict(
    GOLD=100,
    GOLDM=10,
    GOLDTEN=1,
    GOLD10G=1,
    GOLDGUINEA=1,
    GOLDPETAL=1,
    GOLD1G=1,
    SILVER=30,
    SILVERM=5,
    SILVERMIC=1,
    SILVER100=1,
    CRUDEOIL=100,
    CRUDEOILM=10,
    NATURALGAS=1250,
    NATGASMINI=250,
    NATGASLITE=500,
    COPPER=2500,
    ALUMINI=1000,
    ALUMINIUM=5000,
    ZINC=5000,
    ZINCMINI=1000,
    LEAD=5000,
    LEADMINI=1000,
    NICKEL=250,
    MENTHAOIL=360,
    CARDAMOM=100,
    MCXBULLDEX=15,
    MCXMETLDEX=40,
)
NAMES = {
    "BTC": "Bitcoin",
    "ETH": "Ethereum",
    "SOL": "Solana",
    "XRP": "XRP",
    "DOGE": "Dogecoin",
    "RELIANCE": "Reliance Industries",
    "TCS": "Tata Consultancy Services",
    "INFY": "Infosys",
    "HDFCBANK": "HDFC Bank",
    "SBIN": "State Bank of India",
    "ICICIBANK": "ICICI Bank",
    "NIFTYBEES": "Nippon India Nifty 50 ETF",
}


class Problem(Exception):
    pass


class CredentialsRejected(Problem):
    """Stop automatic attempts until credentials change or the user retries."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def get(url, data=None, headers=None, raw=False, timeout=9):
    req = urllib.request.Request(
        url,
        json.dumps(data).encode() if data is not None else None,
        {
            "User-Agent": "Paperdesk/1.0",
            "Accept": "application/json",
            "Content-Type": "application/json",
            **(headers or {}),
        },
    )
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as f:
            buf = f.read(65_000_000)
        return buf if raw else json.loads(buf)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise Problem("Provider rate limit. Waiting to retry.")
        if e.code in (401, 403) and url.startswith("https://data.alpaca.markets/"):
            raise CredentialsRejected("Check the broker credentials and market data permissions.")
        if e.code == 401:
            if url.endswith("/loginByPassword"):
                raise CredentialsRejected(
                    "Angel One rejected the sign-in. Check the PIN and authenticator secret."
                )
            raise Problem("Session rejected. Please reconnect.")
        if e.code == 403:
            raise Problem("Access denied. Check feed permissions and network.")
        raise Problem("Feed returned HTTP %d." % e.code)
    except (OSError, ValueError, urllib.error.URLError):
        raise Problem("Feed unavailable. Check your connection.")


def current(t=None):
    return datetime.fromtimestamp(time.time() if t is None else t, IST)


def datekey(t=None):
    return current(t).date().isoformat()


def pos(x):
    try:
        v = float(x)
        return v if math.isfinite(v) and 0 < v < 1e12 else None
    except (TypeError, ValueError):
        return None


@lru_cache(None)
def expiry(s):
    return datetime.strptime(s, "%d%b%Y").date().isoformat() if s else ""


def indian(row):
    ex, sym, name, kind = (row[k] for k in ("exch_seg", "symbol", "name", "instrumenttype"))
    if (
        "NSETEST" in name
        or not sym
        or ex not in ("NSE", "BSE", "NFO", "BFO", "CDS", "MCX", "NCO", "NCDEX")
    ):
        return
    form = "Option" if kind.startswith("OPT") else "Future" if kind.startswith("FUT") else "Spot"
    mult = 1
    step = int(row["lotsize"]) or 1
    divisor = 10_000_000 if ex == "CDS" else 100
    if kind in ("AMXIDX", "INDEX") or kind.startswith("UND") or kind == "COMDTY":
        asset, form = "Index", "Reference"
    elif ex in ("NFO", "BFO"):
        asset, mult, step = "F&O", step, 1
    elif ex in ("MCX", "NCO", "NCDEX"):
        asset, mult, step = "Commodity", POINTS.get(name), 1
    elif ex == "CDS":
        asset = "FX" if "CUR" in kind else "Bonds"
        mult, step = (1000 if name in ("USDINR", "EURINR", "GBPINR", "JPYINR") else None), 1
    elif ex == "NSE" and re.search(r"-(?:GS|SG|TB|GB|[NYZ][A-Z0-9])$", sym):
        asset = "Bonds"
    else:
        asset = "Equity"
    label = sym[:-3] if sym.endswith("-EQ") else sym
    return dict(
        id=ex + ":" + sym,
        sym=label,
        ex=ex,
        asset=asset,
        form=form,
        name=NAMES.get(name, name),
        root=name,
        cp=(
            sym[-2:]
            if sym.endswith(("CE", "PE"))
            else ("CE" if "CE" in sym[len(name) :] else "PE")
            if form == "Option"
            else None
        ),
        token=str(row["token"]),
        expiry=expiry(row["expiry"]),
        tick=float(row["tick_size"]) / divisor or 0.01,
        mult=mult,
        step=step,
        ccy="INR",
        strike=pos(row["strike"]) and float(row["strike"]) / divisor,
        src="Angel One",
    )


def global_asset(s):
    # Preserve the legacy TD: ledger key for notes, positions, orders and watchlists.
    pair = "/" in s
    if not (s in PAIRS or re.fullmatch(r"[A-Z]{1,6}(?:\.[A-Z])?", s)):
        raise Problem("Use a US ticker or supported currency pair.")
    return dict(
        id="TD:" + s,
        sym=s,
        name=METALS.get(s, s),
        ex="METAL" if s in METALS else "FX" if pair else "US",
        asset="Commodity" if s in METALS else "FX" if pair else "US",
        form="Reference" if pair and s not in DERIV_SYMBOLS else "Spot",
        step=0.01 if s in METALS else 1,
        tick=0.0001
        if s in ("XAG/USD", "USD/MXN", "USD/PLN")
        else 0.01
        if s in METALS or not pair
        else 0.001
        if s.endswith("/JPY")
        else 0.00001,
        mult=1,
        ccy=s.split("/")[1] if pair else "USD",
        src=DERIV if s in DERIV_SYMBOLS else FX_REFERENCE if pair else ALPACA,
    )


def catalog(angel, coins):
    byid = {}
    for row in angel:
        try:
            info = indian(row)
        except (KeyError, ValueError, TypeError):
            continue
        if info:
            byid[info["id"]] = info
    for x in coins:
        s = x["id"]
        if (
            not re.fullmatch(r"[A-Z0-9]{1,20}-USD", s)
            or x["status"] != "online"
            or x.get("trading_disabled")
        ):
            continue
        i = "COIN:" + s
        byid[i] = dict(
            id=i,
            sym=s.replace("-", "/"),
            name=NAMES.get(s[:-4], s[:-4]),
            ex="COIN",
            asset="Crypto",
            form="Spot",
            step=float(x["base_increment"]),
            tick=float(x["quote_increment"]),
            mult=1,
            minimum=pos(x.get("min_market_funds")) or 0,
            ccy="USD",
            src="Coinbase",
        )
    for code, (name, tick) in WORLD_FUTURES.items():
        key = "WORLD:" + code
        byid[key] = dict(
            id=key,
            ex="WORLD",
            sym=name,
            name=name + " futures · " + code,
            asset="Commodity",
            form="Reference",
            mult=None,
            ccy="USD",
            src=FX_REFERENCE,
            step=1,
            tick=tick,
            contract=code,
        )
    for s in US + PAIRS:
        byid["TD:" + s] = global_asset(s)
    for sym, minimum in KRAKEN_FX.items():
        key = "KFX:" + sym
        byid[key] = dict(
            global_asset(sym),
            id=key,
            src="Kraken",
            name="Kraken FX · Midpoint",
            minQty=minimum,
            step=0.00000001,
        )
    return byid


def load_catalog(root):
    return catalog(
        *(
            json.loads(gzip.decompress((root / name).read_bytes()))
            for name in ["angel.json.gz", "coins.json.gz"]
        )
    )


def references(raw):
    out = {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")), skipinitialspace=True):
        try:
            ts = (
                datetime.strptime(r["DATE1"].strip(), "%d-%b-%Y")
                .replace(hour=15, minute=30, tzinfo=IST)
                .timestamp()
            )
            p = pos(r["CLOSE_PRICE"])
            if p:
                out["NSE:" + r["SYMBOL"].strip() + "-" + r["SERIES"].strip()] = quote(
                    p,
                    ts,
                    prev=r["PREV_CLOSE"],
                    high=r["HIGH_PRICE"],
                    low=r["LOW_PRICE"],
                    volume=r["TTL_TRD_QNTY"],
                    source="NSE close",
                    reference=True,
                )
        except (KeyError, ValueError):
            continue
    return out


def quote(p, ts, **fields):
    if not pos(p) or not pos(ts):
        raise Problem("Missing price or exchange timestamp.")
    q = dict(p=float(p), ts=int(ts), seen=int(time.time()))
    for k, v in fields.items():
        q[k] = (
            v
            if k in ("source", "reference")
            else (0.0 if k in ("oi", "volume") and str(v) in ("0", "0.0", "0.00") else pos(v))
        )
    return q


def read_credential_text(path):
    try:
        return subprocess.check_output(
            ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(path)],
            stderr=subprocess.DEVNULL,
            timeout=5,
        ).decode()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise Problem("Cannot read credentials.rtf beside Paperdesk.") from None


def credential_line(line):
    parts = re.split(r"\s*[:=–—-]\s*", line.strip(), maxsplit=1)
    if len(parts) != 2:
        return "", ""
    return re.sub("[^a-z]", "", parts[0].lower()), parts[1].strip()


def read_fields(path):
    fields = {}
    for line in read_credential_text(path).splitlines():
        label, value = credential_line(line)
        if label:
            fields[label] = value
    return fields


def credentials(path):
    d = read_fields(path)
    if not all(d.get(k) for k in ("apikey", "userid", "pin")):
        raise CredentialsRejected("Check api_key, user_id and pin in credentials.rtf beside the app.")
    return d


def angel_seed(fields):
    return next(
        (
            fields[k]
            for k in ("totpsecret", "angeltotpsecret", "angelonetotpsecret", "angeloneapisecret", "totp")
            if fields.get(k)
        ),
        "",
    )


def otp_code(seed, now):
    """RFC 6238, six digits with a 30-second step, generated solely for SmartAPI."""
    if seed.lower().startswith("otpauth://totp/"):
        seed = urllib.parse.parse_qs(urllib.parse.urlsplit(seed).query).get("secret", [""])[0]
    seed = "".join(seed.upper().split()).rstrip("=")
    try:
        key = base64.b32decode(seed + "=" * (-len(seed) % 8))
        if len(key) < 10:
            raise ValueError()
    except (ValueError, binascii.Error):
        raise CredentialsRejected(
            "Check the Angel One authenticator secret in credentials.rtf."
        ) from None
    digest = hmac.digest(key, (int(now) // 30).to_bytes(8, "big"), "sha1")
    offset = digest[-1] & 15
    return f"{(int.from_bytes(digest[offset : offset + 4], 'big') & 0x7FFFFFFF) % 1000000:06d}"


def angel_time(s):
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=IST).timestamp()
        except (ValueError, TypeError):
            pass
    return None


class Angel:
    headers = None
    stream_headers = None

    def request(self, route, body, headers=None):
        h = headers or self.headers
        if not h:
            raise Problem("Connect Angel One first.")
        try:
            obj = get(ANGEL + route, body, h)
        except Problem as e:
            if "Session rejected" in str(e) and h is self.headers:
                self.headers = None
            raise
        if obj.get("status") is True and obj.get("data") is not None:
            return obj["data"]
        if headers is not None:
            code = str(obj.get("errorcode", ""))
            suffix = " (" + code + ")" if re.fullmatch("[A-Z]{2}\\d{4}", code) else ""
            raise CredentialsRejected(
                "Angel One sign-in rejected"
                + suffix
                + ". Check the PIN, authenticator secret and registered network."
            )
        if obj.get("errorcode") in ("AG8001", "AG8002", "AG8003", "AB1010", "AB1011"):
            if h is self.headers:
                self.headers = None
            raise Problem("Angel One session expired. Reconnect with a new code.")
        raise Problem("Angel One rejected the market data request.")

    def connect(self, path, otp=None):
        if otp is not None and not re.fullmatch("[0-9]{6}", otp):
            raise Problem("Enter the current six-digit code.")
        d = credentials(path)
        if otp is None and not angel_seed(d):
            raise CredentialsRejected("Enter the six-digit Angel One authenticator code.")
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("apiconnect.angelone.in", 443))
                local = s.getsockname()[0]
            public = str(ipaddress.ip_address(get("https://api.ipify.org", raw=True).decode().strip()))
        except (ValueError, OSError, Problem):
            raise Problem("Cannot identify the network for Angel One.")
        h = {
            "X-PrivateKey": d["apikey"],
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": local,
            "X-ClientPublicIP": public,
            "X-MACAddress": ":".join("%02x" % b for b in uuid.getnode().to_bytes(6, "big")),
        }
        if otp is None:
            remaining = 30 - time.time() % 30
            if remaining < 5:
                time.sleep(remaining + 0.25)
            otp = otp_code(angel_seed(d), time.time())
        data = self.request(
            "auth/angelbroking/user/v1/loginByPassword",
            {"clientcode": d["userid"], "password": d["pin"], "totp": otp},
            h,
        )
        if not data.get("jwtToken"):
            raise Problem("Sign-in incomplete.")
        self.headers = {**h, "Authorization": "Bearer " + data["jwtToken"]}
        if data.get("feedToken"):
            self.stream_headers = {
                "Authorization": data["jwtToken"],
                "x-api-key": d["apikey"],
                "x-client-code": d["userid"],
                "x-feed-token": data["feedToken"],
            }

    def quotes(self, items):
        groups = defaultdict(list)
        lookup = {}
        for i in items:
            groups[i["ex"]].append(i["token"])
            lookup[(i["ex"], i["token"])] = i["id"]
        data = self.request(
            "secure/angelbroking/market/v1/quote/", {"mode": "FULL", "exchangeTokens": dict(groups)}
        )
        out = {}
        for r in data.get("fetched", []):
            key = lookup.get((r.get("exchange"), str(r.get("symbolToken"))))
            if not key:
                continue
            # Exchange tokens can be recycled after expiry.
            if (
                r.get("tradingSymbol")
                and r["tradingSymbol"].upper().strip() != key.partition(":")[2].upper().strip()
                and key != BENCH
            ):
                continue
            depth = r.get("depth") or {}

            def best(side):
                return next((v.get("price") for v in depth.get(side) or [] if pos(v.get("price"))), None)

            try:
                out[key] = quote(
                    r.get("ltp"),
                    angel_time(r.get("exchFeedTime")) or angel_time(r.get("exchTradeTime")),
                    bid=best("buy"),
                    ask=best("sell"),
                    prev=r.get("close"),
                    high=r.get("high"),
                    low=r.get("low"),
                    volume=r.get("tradeVolume"),
                    oi=r.get("opnInterest"),
                    source="Angel One",
                )
            except Problem:
                continue
        if not out:
            raise Problem("No timestamped quotes returned for this selection.")
        return out

    def bars(self, i, sec):
        names = {
            60: "ONE_MINUTE",
            300: "FIVE_MINUTE",
            900: "FIFTEEN_MINUTE",
            3600: "ONE_HOUR",
            86400: "ONE_DAY",
        }
        days = {60: 6, 300: 10, 900: 20, 3600: 80, 86400: 360}
        if i["ex"] in ("MCX", "CDS"):
            days.update({60: 4, 300: 5, 900: 7, 3600: 28})
        end = current()
        data = self.request(
            "secure/angelbroking/historical/v1/getCandleData",
            dict(
                exchange=i["ex"],
                symboltoken=i["token"],
                interval=names[sec],
                fromdate=(end - timedelta(days=days[sec])).strftime("%Y-%m-%d 00:00"),
                todate=end.strftime("%Y-%m-%d %H:%M"),
            ),
        )
        rows = []
        for b in data[-320:]:
            dt = datetime.fromisoformat(b[0])
            if not dt.tzinfo:
                dt = dt.replace(tzinfo=IST)
            rows.append([int(dt.timestamp()), *map(float, b[1:6])])
        return rows


def coin_quote(i, stats):
    obj = get(COINS + "/" + i["id"][5:] + "/ticker")
    stamp = datetime.fromisoformat(obj["time"][:19]).replace(tzinfo=timezone.utc).timestamp()
    return quote(
        obj["price"],
        stamp,
        bid=obj.get("bid"),
        ask=obj.get("ask"),
        volume=obj.get("volume"),
        prev=stats.get("open"),
        high=stats.get("high"),
        low=stats.get("low"),
        source="Coinbase",
    )


def coin_bars(i, sec):
    rows = get(COINS + "/" + i["id"][5:] + "/candles?granularity=" + str(sec))
    return sorted(
        [[int(t), float(o), float(h), float(l), float(c), float(v)] for t, l, h, o, c, v in rows]
    )


def kraken_bars(i, sec):
    symbol = i["sym"]
    if symbol not in KRAKEN_FX:
        raise Problem("Unsupported Kraken pair.")
    params = urllib.parse.urlencode({"pair": symbol.replace("/", ""), "interval": sec // 60})
    obj = get("https://api.kraken.com/0/public/OHLC?" + params)
    if obj.get("error"):
        raise Problem("Kraken history is unavailable.")
    (rows,) = [v for k, v in obj["result"].items() if k != "last"]
    return [
        [int(t), float(o), float(h), float(l), float(c), float(v)]
        for t, o, h, l, c, _, v, _ in rows[-300:]
    ]


def public_reference(i, sec=None):
    """Informational prices only. Never put these in the paper execution book."""
    if i["src"] not in (ALPACA, FX_REFERENCE) or i["ex"] not in ("FX", "US", "WORLD"):
        raise Problem("No public reference for this market.")
    symbol = i["contract"] if i["ex"] == "WORLD" else i["sym"].replace(".", "-")
    if i["ex"] == "FX":
        symbol = ("INR" if symbol == "USD/INR" else symbol.replace("/", "")) + "=X"
    interval, span = {
        60: ("1m", "5d"),
        300: ("5m", "5d"),
        900: ("15m", "1mo"),
        3600: ("60m", "3mo"),
        86400: ("1d", "1y"),
    }.get(sec, ("1m", "1d"))
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + urllib.parse.quote(symbol, safe="=")
    endpoint = url + "?interval=" + interval + "&range=" + span
    try:
        response = get(endpoint, timeout=6)
    except Problem as e:
        if not sec or not str(e).startswith(("Feed unavailable.", "Feed returned HTTP 5")):
            raise
        time.sleep(0.25)
        response = get(endpoint, timeout=10)
    res = response["chart"].get("result")
    if not res:
        raise Problem("Public reference unavailable.")
    data = res[0]
    m = data["meta"]
    if i["ex"] == "WORLD" and m.get("instrumentType") != "FUTURE":
        raise Problem("Unexpected commodity reference.")
    if m.get("symbol") != symbol or m.get("currency") != i["ccy"]:
        raise Problem("No matching reference for this ticker.")
    if sec:
        prices = data["indicators"]["quote"][0]
        bars = []
        for j, t in enumerate(data.get("timestamp", [])):
            row = [prices[k][j] for k in ("open", "high", "low", "close")]
            if all(pos(v) for v in row):
                bars.append([t, *row, (prices.get("volume") or [0] * len(data["timestamp"]))[j] or 0])
        return bars[-300:]
    return quote(
        m.get("regularMarketPrice"),
        m.get("regularMarketTime"),
        source="Yahoo Finance",
        reference=True,
        prev=m.get("chartPreviousClose"),
        high=m.get("regularMarketDayHigh"),
        low=m.get("regularMarketDayLow"),
        volume=m.get("regularMarketVolume"),
    )
