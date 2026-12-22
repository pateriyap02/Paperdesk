"""Observed IST daily account marks. No filling missing days or synthetic returns."""

import math
from statistics import mean, stdev
from markets import datekey
from datetime import date


def reduced(rows, column=1):
    """Preserve extrema and endpoints in time order, including one-minute crashes."""
    if len(rows) <= 1800:
        return rows
    step = math.ceil(len(rows) / 850)
    keep = {0, len(rows) - 1}
    for start in range(0, len(rows), step):
        block = range(start, min(start + step, len(rows)))

        def value(j):
            return rows[j][column]

        keep.update([min(block, key=value), max(block, key=value)])
    return [rows[j] for j in sorted(keep)]


def div(a, b):
    return a / b if abs(b) > 1e-14 else None


def annual(x, n):
    if x <= 0 or n < 30:
        return None
    return math.expm1(math.log(x) * 365 / n)


def analyze(points, fills, start, rf):
    days = {}
    for t, nav, bench in points:
        days[datekey(t)] = (t, nav, bench)
    series = list(days.values())
    r = []
    returns = []
    pairs = []
    monthly = {}
    peak = start
    bottom = 0
    dd = []
    highs = 0
    longest = 0
    for j, (t, nav, b) in enumerate(series):
        peak = max(peak, nav)
        draw = nav / peak - 1
        bottom = min(bottom, draw)
        dd.append([t, draw])
        highs = highs + 1 if draw < 0 else 0
        longest = max(highs, longest)
        if j:
            t0, p, a = series[j - 1]
            if p <= 0:
                continue
            ret = nav / p - 1
            # A gap is not a one-day observation.
            if (date.fromisoformat(datekey(t)) - date.fromisoformat(datekey(t0))).days != 1:
                continue
            r.append(ret)
            returns.append([t, ret])
            m = datekey(t)[:7]
            monthly[m] = (monthly.get(m, 0) + 1) * (1 + ret) - 1
            if a and b:
                pairs.append((ret, b / a - 1))
    # Intraday observed peak-to-trough risk is distinct from the daily series.
    running = start
    intraday = 0
    observed = []
    high_at = points[0][0]
    peak_at = trough_at = recovered_at = None
    worst_loss = 0
    for t, nav, _ in points:
        if nav >= running:
            high_at = t
            running = nav
            if trough_at and not recovered_at:
                recovered_at = t
        d = nav / running - 1
        observed.append([t, d])
        if d < intraday:
            intraday = d
            peak_at, trough_at, recovered_at = high_at, t, None
            worst_loss = running - nav
    n = len(r)
    span = (series[-1][0] - series[0][0]) / 86400
    cg = annual(series[-1][1] / start, span)
    metrics = dict(
        cagr=cg,
        maxDD=bottom,
        markDD=intraday,
        underwater=longest,
        draw=reduced(observed),
        peakAt=peak_at,
        troughAt=trough_at,
        recoveredAt=recovered_at,
        worstLoss=worst_loss,
        currentDD=observed[-1][1],
        highWater=running,
        returns=returns[-730:],
        completed=[v for t, v in returns if datekey(t) != datekey(points[-1][0])][-730:],
        daily=n,
        paired=len(pairs),
        months=list(monthly.items())[-24:],
        calmar=div(cg, abs(bottom)) if cg is not None else None,
        ulcer=math.sqrt(mean(v * v for _, v in dd)),
        sampleDays=len(days),
        span=span,
    )
    target = (1 + rf / 100) ** (1 / 365) - 1
    if n >= 2:
        mu, sd = mean(r), stdev(r)
        downside = math.sqrt(mean(min(v - target, 0) ** 2 for v in r))
        metrics.update(
            best=max(r),
            worst=min(r),
            dailyAvg=mu,
            vol=sd * math.sqrt(365),
            downside=downside * math.sqrt(365),
            sharpe=div((mu - target) * math.sqrt(365), sd),
            sortino=div((mu - target) * math.sqrt(365), downside),
            omega=div(sum(max(v - target, 0) for v in r), sum(max(target - v, 0) for v in r)),
            positive=sum(v > 0 for v in r) / n,
        )
        if sd > 0 and n >= 4:
            z = [(v - mu) / sd for v in r]
            metrics.update(
                skew=n / ((n - 1) * (n - 2)) * sum(x**3 for x in z),
                kurtosis=n * (n + 1) / ((n - 1) * (n - 2) * (n - 3)) * sum(x**4 for x in z)
                - 3 * (n - 1) ** 2 / ((n - 2) * (n - 3)),
            )
        if n >= 20:
            tail = sorted(r)[: math.ceil(n * 0.05)]
            metrics.update(var95=-tail[-1], es95=-mean(tail))
    if len(pairs) >= 3:
        x, y = zip(*pairs)
        mx, my = mean(x), mean(y)
        cov = sum((a - mx) * (b - my) for a, b in pairs) / (len(x) - 1)
        beta = div(cov, stdev(y) ** 2)
        track = stdev(a - b for a, b in pairs)
        corr = div(cov, stdev(x) * stdev(y))
        metrics.update(
            beta=beta,
            correlation=corr,
            r2=corr**2 if corr is not None else None,
            alpha=365 * ((mx - target) - beta * (my - target)) if beta is not None else None,
            tracking=track * math.sqrt(365),
            information=div((mx - my) * math.sqrt(365), track),
            treynor=div(365 * (mx - target), beta) if beta is not None else None,
        )
    trades = [f["net"] for f in fills if f["closed"]]
    wins = [p for p in trades if p > 0]
    losses = [p for p in trades if p < 0]
    nw, nl = len(wins), len(losses)
    metrics.update(
        closed=len(trades),
        wins=nw,
        losses=nl,
        profitFactor=div(sum(wins), -sum(losses)),
        expectancy=mean(trades) if trades else None,
        winRate=div(nw, len(trades)),
        avgWin=mean(wins) if wins else None,
        avgLoss=mean(losses) if losses else None,
        biggest=max(trades, default=None),
        smallest=min(trades, default=None),
        payoff=mean(wins) / -mean(losses) if wins and losses else None,
        turnover=sum(f["value"] for f in fills) / start,
        fees=sum(f["fee"] for f in fills),
        volume=sum(f["value"] for f in fills),
        slip=sum(f["slip"] for f in fills),
    )
    return metrics
