"""Cross-sectional diagnostics on matched, completed daily market closes."""

import math
from statistics import mean
from datetime import date, datetime, timezone
from markets import datekey, pos


def closes(rows, now, exchange):
    # Exclude any session whose end may still be in the future.
    def day(t):
        if exchange == "COIN":
            return datetime.fromtimestamp(t, timezone.utc).date().isoformat()
        return datekey(t)

    today = day(now)
    return {day(r[0]): float(r[4]) for r in rows if len(r) > 4 and pos(r[4]) and day(r[0]) < today}


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def norm(x):
    total = sum(x)
    return [a / total for a in x]


def clusters(corr, threshold=0.65):
    """Complete linkage. Merge only if every cross-pair clears the cutoff."""
    groups = [[i] for i in range(len(corr))]
    while len(groups) > 1:
        score, i, j = max(
            (min(corr[a][b] for a in groups[i] for b in groups[j]), i, j)
            for i in range(len(groups))
            for j in range(i + 1, len(groups))
        )
        if score < threshold:
            break
        groups[i].extend(groups.pop(j))
    return [next(j + 1 for j, g in enumerate(groups) if i in g) for i in range(len(corr))]


def weights(matrix):
    # Non-negative coordinate descent on signed exposures. The final normalization
    # imposes unit gross. Risk parity uses an equal log-barrier budget per name.
    n = len(matrix)
    out = []
    for parity in (False, True):
        x = [0.0] * n
        for _ in range(500):
            delta = 0
            for i, row in enumerate(matrix):
                v = row[i]
                other = dot(row, x) - v * x[i]
                new = (
                    (math.sqrt(other * other + 4 * v) - other) / (2 * v)
                    if parity
                    else max(0, (1 - other) / v)
                )
                delta = max(delta, abs(new - x[i]) / (1 + abs(new)))
                x[i] = new
            if delta < 1e-8:
                break
        out.append(norm(x))
    return out


def model(positions, histories):
    if not positions:
        return dict(note="Choose positions or a watchlist to analyze.")
    keys = list(positions)
    samples = [histories.get(k, {}) for k in keys]
    missing = [k for k, s in zip(keys, samples) if len(s) < 21]
    if missing:
        return dict(
            note="At least 21 completed daily closes are needed per instrument.", missing=missing
        )
    days = sorted(set.intersection(*(set(s) for s in samples)))[-127:]
    if len(days) < 21:
        return dict(note="Fewer than 20 matched return intervals.", observations=max(len(days) - 1, 0))
    pairs = [
        (a, b)
        for a, b in zip(days, days[1:])
        if (date.fromisoformat(b) - date.fromisoformat(a)).days <= 5
    ]
    n = len(pairs)
    if n < 20:
        return dict(note="Too few matched returns after excluding long gaps.", observations=n)
    series = [[s[b] / s[a] - 1 for a, b in pairs] for s in samples]
    centered = [[v - m for v in r] for r in series for m in [mean(r)]]
    cov = [[dot(x, y) / (n - 1) for y in centered] for x in centered]
    sd = [math.sqrt(r[i]) for i, r in enumerate(cov)]
    zero = [k for k, v in zip(keys, sd) if v < 1e-9]
    if zero:
        return dict(note="A price series has zero variance. Correlations are undefined.", missing=zero)
    cor = [
        [max(-1, min(1, v / (sd[i] * sd[j]))) for j, v in enumerate(row)] for i, row in enumerate(cov)
    ]
    signs = [1 if positions[k] >= 0 else -1 for k in keys]
    risk = [
        [v if i == j else 0.85 * v * signs[i] * signs[j] for j, v in enumerate(row)]
        for i, row in enumerate(cov)
    ]
    gross = sum(abs(v) for v in positions.values())
    if not gross:
        return dict(note="No gross exposure.")
    w = [abs(v) / gross for v in positions.values()]
    mv, rp = weights(risk)
    marginal = [dot(row, w) for row in risk]
    var = dot(marginal, w)
    contribution = [a * b / var for a, b in zip(marginal, w)]
    signed = [s * x for s, x in zip(signs, w)]
    returns = [dot(signed, r) for r in zip(*series)]
    losses = sorted(-v for v in returns)
    ewma = var
    for v in returns:
        ewma = 0.94 * ewma + 0.06 * v * v
    tail = losses[-math.ceil(0.05 * n) :]

    def vol(x):
        return math.sqrt(max(0, dot(x, [dot(row, x) for row in risk])))

    return dict(
        keys=keys,
        observations=n,
        start=pairs[0][0],
        end=pairs[-1][1],
        corr=cor,
        clusters=clusters(cor),
        momentum=[math.prod(1 + v for v in row[-20:]) - 1 for row in series],
        ewma=math.sqrt(ewma),
        returns=returns,
        weight=w,
        sd=sd,
        contribution=contribution,
        minVar=mv,
        parity=rp,
        vol=vol(w),
        mvVol=vol(mv),
        rpVol=vol(rp),
        historical=tail[0],
        shortfall=mean(tail),
        normal=1.6448536269514722 * vol(w),
        diversification=dot(sd, w) / vol(w),
        gross=gross,
    )
