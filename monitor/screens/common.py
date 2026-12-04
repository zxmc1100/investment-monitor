"""Presentation helpers shared by every screen module: JSON-safe numbers, KPI nodes, chart
thinning and epoch axes, and the readiness check of the optimizer screens. No financial math
lives here."""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

from monitor.data.buffer import never_quoted
from monitor.portfolio.ledger import ADDS, fifo
from monitor.portfolio import snapshot

PUB, PRIV = "public", "private"
# every period chooser's names, the same everywhere: the charts' ranges (web/app/ranges.js rangeStart) and POSITIONS'
# chips (port.PERIODS)
RANGES = ["1D", "1W", "1M", "3M", "6M", "YTD", "1Y", "ALL"]
PRICE_KEY = "● BUY ● SELL · ┄ AVG COST · P&L % →"     # price_chart's legend, in the panel's context
MAX_POINTS = 1000
NEEDS_TWO = "NEEDS AT LEAST TWO PRICED POSITIONS"


def two_priced(ctx) -> str | None:
    """OPT / RISK cold reason: NEEDS_TWO while fewer than two open positions are priced — a
    position counts until the quote buffer knows Yahoo never priced it (a cold start knows nothing,
    so the compute runs). An unreadable book is no reason: the compute then reports the error."""
    try:
        held = list(snapshot.load_book(ctx.portfolio_csv)["holdings"])
    except Exception:
        return None
    priced = set(held) - never_quoted(held, buffer_dir=ctx.buffer_dir)
    return NEEDS_TWO if len(priced) < 2 else None


def num(v) -> float | None:
    """JSON-safe number: None/NaN/inf → None, numpy → float."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def kpi(k: str, v, fmt: str, vis: str = PRIV) -> dict:
    return {"k": k, "v": v if isinstance(v, str) else num(v), "fmt": fmt, "vis": vis}


def thin_index(idx: pd.DatetimeIndex, n: int = MAX_POINTS) -> pd.DatetimeIndex:
    if len(idx) <= n:
        return idx
    if n < 2:
        return idx[-1:]
    sel = idx[:: math.ceil((len(idx) - 1) / (n - 1))]
    return sel if sel[-1] == idx[-1] else sel.append(idx[-1:])


def epoch(idx) -> list[int]:
    return [int(pd.Timestamp(t).timestamp()) for t in idx]


def day_steps(x: list[int]) -> dict:
    """A chart's x for the payload as whole days (`xd`): the first since the epoch, then each point's days after the one
    before — chart.js chartSource / tui chart_source add them back up. A 10-digit epoch a point cost more than the price
    it dates. Any x off a day boundary keeps its epochs (`x`)."""
    if any(t % 86400 for t in x):
        return {"x": x}
    d = [t // 86400 for t in x]
    return {"xd": d[:1] + [b - a for a, b in zip(d, d[1:])]}


def bar_on_or_after(idx: pd.DatetimeIndex, d) -> pd.Timestamp | None:
    i = idx.searchsorted(pd.Timestamp(d))
    return idx[i] if i < len(idx) else None


def price_chart(hist: pd.Series, txns: list[dict], avg: float | None = None) -> dict:
    """A line's price with your trades on it, as SEC's PRICE draws it: {x, series: PRICE, a BUY or SELL marker per trade
    (a bonus is a BUY), pnl_base: the average cost of the shares held} — the renderers draw that cost as a dashed level
    and read P&L % against it on the right. Every session. A marker travels alone (`at`: its index, ranges.expandAt
    pads it): a whole-length array of nulls per side cost more than the price line; x travels as day steps (day_steps).
    Each carries its `trade` for the tip (chart.js tradeTip): side, shares, € amount (fees in), price per share, the
    shares held and the average cost before → after it (ledger.fifo), a sale's gain. Empty (no x) under two closes."""
    hist = hist.dropna()
    if len(hist) < 2:
        return {"x": [], "series": []}
    bars = {t["date"]: bar_on_or_after(hist.index, t["date"]) for t in txns}
    idx = hist.index.union(pd.DatetimeIndex([b for b in bars.values() if b is not None]))     # every trade's bar
    y = [num(round(float(v), 4)) for v in hist.reindex(idx)]
    marks, steps = [], fifo(txns)["steps"]
    for k, t in enumerate(txns):
        b = bars[t["date"]]
        if b is None or pd.Timestamp(t["date"]) < hist.index[0]:   # before the history: no marker
            continue
        i, buy = idx.get_loc(b), t["action"] in ADDS
        was, now = steps[k - 1] if k else {"held": 0.0, "avg": None}, steps[k]
        r4 = lambda v: None if v is None else num(round(v, 4))  # noqa: E731
        trade = {"side": t["action"].upper(), "shares": num(t["shares"]), "amount": num(t["price"]), "pps": num(t["pps"]),
                 "held": [r4(was["held"]), r4(now["held"])], "avg": [r4(was["avg"]), r4(now["avg"])],
                 **({"gain": num(round(now["gain"], 2))} if now["gain"] is not None else {})}
        marks.append({"name": "BUY" if buy else "SELL", "role": "buy" if buy else "sell", "kind": "markers", "at": i,
                      "y": [y[i]], "trade": trade})
    return {**day_steps(epoch(idx)), **({"pnl_base": num(round(avg, 4))} if avg else {}),
            "series": [{"name": "PRICE", "role": "primary", "kind": "line", "y": y}, *marks]}


def session_day(quotes: dict, today: date | None = None) -> date | None:
    """Date of the latest quoted session when it is not today (weekend, holiday, pre-open) — a
    DAY % then describes that session and the screen says so. None on a trading day."""
    dates = [v["date"] for v in quotes.values() if v and v.get("date")]
    if not dates or max(dates) >= (today or date.today()).isoformat():
        return None
    return date.fromisoformat(max(dates))


def rebased(s: pd.Series, points: int = 52) -> list[float] | None:
    """The last year of a close series, ~`points` samples (last close kept), rebased to 100 — the
    public shape of a price path never carries its level."""
    s = s.dropna()
    if len(s) < 2:
        return None
    s = s[s.index >= s.index[-1] - pd.Timedelta(days=365)]
    pts = s.iloc[:: max(1, len(s) // points)]
    if pts.index[-1] != s.index[-1]:
        pts = pd.concat([pts, s.iloc[-1:]])
    base = float(s.iloc[0])
    return [num(round(float(v) / base * 100, 4)) for v in pts] if base else None
