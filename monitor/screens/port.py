"""PORT — Portfolio Monitor.

Assembles the typed-panel payload from the portfolio snapshot tiers. The only arithmetic
here is presentation (weights, day %, thinning, sector roll-up); every financial figure
comes from monitor.portfolio.snapshot. NaN never leaves this module (_num → None).
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from monitor import config
from monitor.data.buffer import cached_pay_dates
from monitor.data.instruments import BENCHMARKS
from monitor.portfolio import snapshot
from monitor.portfolio.analytics import bench_live, daily_flows, live_step, twr_index, year_returns
from monitor.portfolio.dividends import T2_HOMES
from monitor.portfolio.meta import exposure_breakdown, region_totals
from monitor.screens.base import Ctx, Screen
from monitor.screens.common import PRIV, PUB, RANGES, epoch as _epoch, kpi as _kpi, num as _num, session_day, thin_index as _thin_index
from monitor.screens.identity import identify

MAX_POINTS = 1000          # chart thinning cap
SPARK_POINTS = 52          # ~weekly over one year
PAY_ASKS = 3               # US lines whose dividend pay dates are asked per quote run (~2 s each, weekly)
BENCH = (("S&P 500", "SPX"), ("Nasdaq 100", "NDX"), ("MSCI World", "MSCI W"),
         ("FTSE All-World", "FTSE AW"), ("Euro Stoxx 50", "STOXX50"), ("Emerging Markets", "EM"),
         ("Gold", "GOLD"), ("Bitcoin", "BTC"), ("Fixed Income", "BONDS"))
HEADLINE = "MSCI World"      # SUMMARY's vs: your ROI against this benchmark's on the same cash (pp)
VS = f"YOU vs {BENCHMARKS[HEADLINE][0].split('.')[0]}"    # named by its fund: "YOU vs IWDA"
# each benchmark's colour on every chart (PORT, BOOKS): the slot it always had on PORT, after YOU (chart.js PALETTE)
ROW_COLOR = "#ff4081"      # the POSITIONS cursor row's own line on the ROI chart (_rows): none of the benchmarks'
BENCH_COLOR = {"SPX": "#4fc3f7", "NDX": "#e040fb", "MSCI W": "#00e676", "FTSE AW": "#ffeb3b", "STOXX50": "#ff7043",
               "EM": "#9575cd", "GOLD": "#26a69a", "BTC": "#bdbdbd", "BONDS": "#ffa028"}
DEPS = ("monitor.config", "monitor.screens.port", "monitor.screens.common", "monitor.screens.base", "monitor.portfolio.snapshot",
        "monitor.portfolio.analytics", "monitor.portfolio.ledger", "monitor.portfolio.meta",
        "monitor.data.buffer", "monitor.data.yahoo", "monitor.data.instruments", "monitor.screens.identity",
        "monitor.universe.lookup", "monitor.portfolio.dividends", "monitor.data.nasdaq")

# {tax}, {taxed} and {fee} are filled from the settings in effect when the payload assembles (help_entries)
HELP = [
    {"h": "ROI", "vis": PUB, "body": "Total P&L divided by every euro ever spent on buys. Sale "
     "proceeds and dividends received (after {taxed}) count as "
     "cash, so selling never reads as a loss. Bonus shares (Saveback) cost nothing, so their value "
     "is gain. Interest on cash is not included. Cumulative; ignores timing."},
    {"h": f"{VS} (CASH-FLOW MATCHED)", "vis": PUB, "body": f"Your ROI less the ROI of {VS[7:]} (the MSCI World fund) "
     "bought with the same cash flows (the same euros on the same days, the same order fee), in percentage points — "
     "the ROI chart's YOU and MSCI W lines today. One fund's own P&L in POSITIONS is not this: it counts only the money "
     "that went into that line, on its own dates. "
     "Above 0: your picks beat simply buying the world index fund with that money; below 0: they cost you."},
    {"h": "XIRR /YR", "vis": PUB, "body": "Money-weighted annual return on your dated cash flows "
     "(buys out; sells, dividends and today's value in). Rewards deploying early."},
    {"h": "YTD", "vis": PUB, "body": "This calendar year, two ways. YTD is how much your money grew: "
     "this year's gain (value now + sells + dividends - value on 1 Jan - buys) divided by the money at "
     "work - the value on 1 Jan plus each euro you paid in, counted only for the part of the year it was "
     "invested (money-weighted, like XIRR for the year). What you pay in is never growth. YTD TWR is "
     "time-weighted: each day's return with that day's deposits and withdrawals taken out, chained, so "
     "only performance moves it (how funds report). Bonus shares count as gain; interest on cash is not "
     "included. Alt+1 shows every year since the first trade: the first and last day's value, the "
     "growth, the time-weighted return and the gain."},
    {"h": "DAY", "vis": PUB, "body": "Last price vs previous close per position; the portfolio "
     "figure is the sum of shares x change over yesterday's value. Before the open it shows the "
     "last session. The chips on POSITIONS' title (or ⌥P · Alt+P; p in the terminal client) show 1W, 1M, 3M, 6M, "
     "YTD, 1Y or ALL instead: each line's gain since the close before the period — its value now less its value then, plus its "
     "sales and dividends since, less its buys since — over its value then plus those buys. TOTAL is the ROI "
     "chart's ROI over the same period (1M = 31 days); ALL, since the first trade, is its ROI."},
    {"h": "ROI vs SAME CASH ELSEWHERE", "vis": PUB, "body": "Every euro spent on a buy is "
     "virtually invested in each benchmark on the same day (USD benchmarks at that day's EUR/USD), "
     "less the same {fee} EUR order fee you paid (savings-plan buys are free). Your line counts "
     "dividends as cash received after tax; benchmarks are total return before tax (dividends "
     "reinvested). A window — 1M, 6M, YTD, 1Y or a period dragged on the chart — is measured from the close "
     "before it, three ways (chips, or Option/Alt + the initial): ROI, MWR, TWR — see ROI · MWR · TWR. It "
     "opens on YTD. ALL: since your first trade. Hover the chart to read every line on that date. The POSITIONS "
     "cursor row is drawn too, in pink: that line's ROI on its own money (its buys in, its sales and dividends out), so a "
     "window ends where the row's period column does; click its name in the legend to hide it for every row."},
    {"h": "ROI · MWR · TWR (⌥R · ⌥M · ⌥T — Alt on Windows / Linux)", "vis": PRIV, "body": "The ROI chart's three "
     "views of the period shown (or dragged), each line from 0 at the close before it. ROI (default) — return "
     "on investment: the gain since then over the value held then plus every euro bought since; a buy made "
     "yesterday counts in full, as if it had been there from the start, and before the window does not matter "
     "(ALL: your ROI line). MWR — money-weighted return (Modified Dietz): the same gain over the money at work, "
     "each euro counted for the share of the period it was invested — the YTD KPI over a calendar year. "
     "TWR — time-weighted return: each day's buys, sales and dividends taken out of that day, so adding money "
     "never reads as a gain or a loss — how the holdings performed, the measure to compare with an index; "
     "benchmarks are then their own total return in EUR less the order fees (over a calendar year your line "
     "is YTD TWR at the last close; ALL: from before your first trade, so its fee counts). Over a period you "
     "added a lot of money in, TWR reads higher than ROI: it scores the holdings, not the money."},
    {"h": "DIVIDENDS", "vis": PRIV, "body": "Each dividend with its ex date (who gets it: the shares you held "
     "before that day), its pay date (when the money arrives) and the net after {taxed}. NEXT: the next ex "
     "date from Yahoo's calendar, per share its last. DUE: the ex date has passed, the money is not in yet. PAID: "
     "the last 12 months. Exact dates and amounts come from your broker: TRADES → IMPORT CSV FILE… with a Trade "
     "Republic export writes them to input/dividends.csv (you can add an announced payment there too, with its "
     "date: due until then). Otherwise Yahoo's per-share amount less tax, and the pay date of a US company's home "
     "line (Nasdaq's dividend history, Yahoo's profile of the US line - found by the company's name). Marked ~ "
     "when estimated: how long this line's past dividends took to arrive; else its market's rule (two business "
     "days after the ex date in Germany, France, Italy, Spain, Switzerland, Austria, Belgium, Portugal); else "
     "your other lines' gap. A dividend is cash - in ROI, YTD and ACCOUNTING - from its pay date; ACCOUNTING "
     "lists the due ones apart."},
    {"h": "RISK", "vis": PUB, "body": "Vol, Sharpe, Sortino, drawdowns, VaR / CVaR, best and worst day and "
     "up days (the share of days that rose) from the daily portfolio ROI series since the first trade; beta, "
     "alpha, tracking error and info ratio vs the cash-flow-matched S&P 500."},
    {"h": "RISK in euros", "vis": PRIV, "body": "MAX DD / CUR DD in euros: total P&L below its best close so far - "
     "the deepest such dip, and today's. New money doesn't count, so a buy never reads as a drawdown. VaR95 / "
     "CVaR95 in euros: the daily % in today's value."},
    {"h": "ALLOCATION", "vis": PUB, "body": "Sector and country weights of the whole book. The MSCI "
     "World ETF is looked through with approximate index weights (marked *, rebalanced quarterly). "
     "Its view maximized (Alt+4) shows every sector and country with the positions behind each, and region "
     "totals."},
    {"h": "STALE / NO PRICE", "vis": PUB, "body": "A failed quote keeps the last good price and "
     "marks the row red. A ticker never priced shows NO PRICE and is carried at cost until a "
     "quote arrives."},
    {"h": "NET INVESTED vs NET COST BASIS", "vis": PRIV, "body": "Net invested is out-of-pocket "
     "cash (buys minus sells). Net cost basis is the cost still at work in open positions, bonus "
     "shares at the value Trade Republic books them. The gap is realized profit already banked "
     "plus bonus shares received."},
    {"h": "INTEREST ON CASH", "vis": PRIV, "body": "Interest Trade Republic paid on uninvested cash, "
     "from interest.csv next to the portfolio CSV (Date,Amount in EUR). Shown in ACCOUNTING for "
     "the record; it is not an investment return, so ROI, XIRR and YTD leave it out."},
]

# POSITIONS' period chips besides 1D: (chip, row key, days back; None = since 1 Jan, 0 = since the first trade) — the
# ROI chart's ranges, day for day (ranges.rangeStart: 1M = 31 days); with 1D they are RANGES.
PERIODS = (("1W", "w1", 7), ("1M", "m1", 31), ("3M", "m3", 92), ("6M", "m6", 183), ("YTD", "ytd", None),
           ("1Y", "y1", 366), ("ALL", "all", 0))
assert ["1D", *(name for name, _, _ in PERIODS)] == RANGES

POS_COLS = [
    {"k": "tkr", "label": "TKR", "fmt": "tkr", "vis": PUB},
    {"k": "name", "label": "NAME", "fmt": "text", "vis": PUB},
    {"k": "shrs", "label": "SHRS", "fmt": "num:4", "vis": PRIV, "align": "r", "lo": True},   # lo: gives way first
    {"k": "avg", "label": "AVG", "fmt": "num:2", "vis": PRIV, "align": "r", "lo": True},
    {"k": "last", "label": "LAST", "fmt": "num:2", "vis": PRIV, "align": "r"},
    {"k": "day", "label": "DAY%", "fmt": "pct+:2", "vis": PUB, "align": "r", "pick": "1D"},
    {"k": "daye", "label": "DAY €", "fmt": "eur+", "vis": PRIV, "align": "r", "pick": "1D"},
    *({"k": k + e, "label": f"{name}{sign}", "fmt": fmt, "vis": vis, "align": "r", "pick": name}
      for name, k, _ in PERIODS
      for e, sign, fmt, vis in (("", "%", "pct+", PUB), ("e", " €", "eur+", PRIV))),
    {"k": "value", "label": "VALUE", "fmt": "eur", "vis": PRIV, "align": "r"},
    {"k": "wt", "label": "WT%", "fmt": "pct", "vis": PUB, "align": "r"},
    {"k": "pnl", "label": "P&L €", "fmt": "eur+", "vis": PRIV, "align": "r"},
    {"k": "pnlp", "label": "P&L%", "fmt": "pct+", "vis": PUB, "align": "r"},
    {"k": "p1y", "label": "1Y", "fmt": "spark", "vis": PUB, "lo": True},
]


def help_entries() -> list[dict]:
    """HELP with today's settings filled in (settings.toml can change while the server runs)."""
    taxed = ("what the company's home country withholds (your tax-free allowance covers the German tax)"
             if config.TAX_FREE_ALLOWANCE else f"{config.DIVIDEND_TAX * 100:g} % dividend tax")
    vals = {"tax": f"{config.DIVIDEND_TAX * 100:g}", "taxed": taxed, "fee": f"{config.ORDER_FEE_EUR:g}"}
    return [{**h, "body": h["body"].format(**vals)} for h in HELP]


# ── compute ──────────────────────────────────────────────────────────────────

def compute(tier: str, ctx: Ctx) -> dict:
    book = snapshot.load_book(ctx.portfolio_csv)
    if tier == "quote":
        # name / sector / country of every line ever traded — a new holding needs no code edit
        ident = identify({t["ticker"] for t in book["transactions"]}, buffer_dir=ctx.buffer_dir)
        # every line's home country, and the dividend dates of its company's US listing — a few asks per run, never
        # for a market whose rule is known (T2_HOMES) — read back by every tier's dividends (dividend_records)
        cached_pay_dates({t: {"name": r["name"], "country": r["country"]} for t, r in ident.items()},
                         ask={t for t, r in ident.items() if r["country"] not in T2_HOMES | {"Unknown"}},
                         max_asks=PAY_ASKS, buffer_dir=ctx.buffer_dir)
        q = snapshot.quote_tier(book, force=ctx.force, buffer_dir=ctx.buffer_dir)
        if ctx.equity_log is not None:
            snapshot.log_equity(ctx.equity_log, q["acct"])
        q["ident"] = ident
        q["bench"] = snapshot.bench_quotes(force=ctx.force, buffer_dir=ctx.buffer_dir)
        return q
    if tier == "daily":
        return snapshot.daily_tier(book, force=ctx.force, buffer_dir=ctx.buffer_dir)
    raise ValueError(f"PORT has no {tier!r} tier")


# ── helpers ──────────────────────────────────────────────────────────────────

def _spark(history: pd.DataFrame, t: str) -> list[float] | None:
    if history is None or history.empty or t not in history.columns:
        return None
    s = history[t].dropna()
    if len(s) < 2:
        return None
    s = s[s.index >= s.index[-1] - pd.Timedelta(days=365)]
    pts = s.iloc[:: max(1, len(s) // SPARK_POINTS)]
    if pts.index[-1] != s.index[-1]:
        pts = pd.concat([pts, s.iloc[-1:]])
    base = float(s.iloc[0])
    if not base:
        return None
    # rebased to 100: the public shape never carries the absolute price level (== LAST)
    return [_num(round(float(v) / base * 100, 4)) for v in pts]


# ── panels ───────────────────────────────────────────────────────────────────

def _session_day(q: dict) -> date | None:
    """Date of the latest quoted session when it is not today (weekend, holiday, pre-open) — DAY %
    then describes that session, and the screen says so. None on a trading day."""
    return session_day(q.get("quotes") or {})


def _pos_cols(q: dict) -> list[dict]:
    """POS_COLS, with DAY% naming its session when that session is not today ("DAY% · FRI")."""
    day = _session_day(q)
    if day is None:
        return POS_COLS
    return [{**c, "label": f"DAY% · {day.strftime('%a').upper()}"} if c["k"] == "day" else c for c in POS_COLS]


def _summary_context(q: dict) -> str:
    text = f"AS OF {q['as_of'][11:16]}" if q["as_of"] else ""
    day = _session_day(q)
    if day is not None:
        text += f"{' · ' if text else ''}DAY = {day.strftime('%a').upper()} {day.day:02d} {day.strftime('%b').upper()}"
    return text


def _summary(q: dict, d: dict) -> dict:
    """KPIs, plus `years` (shown when maximized): every calendar year since the first trade — the value on
    its first and last day, its growth (v: money-weighted, payments excluded), the time-weighted return (v2)
    and the euro gain. Public: the two percentages, like XIRR; the euro values private."""
    a = q["acct"]
    value = _live_value(q)
    today = date.today()
    years = year_returns(d["hold"], q["txns"], q["dividends"], live_value=value, today=today)
    cur = next((y for y in years if y["year"] == today.year), {})
    # six columns, rows lined up with RISK's beside it: what you read first big, the money behind it small; a
    # figure in € and % is one cell two columns wide (_pair)
    return {"id": "summary", "n": 1, "title": "SUMMARY", "type": "kpi", "span": 6, "vis": PUB, "kcols": 6,
            "context": {"text": _summary_context(q), "vis": PUB},
            "items": _tiers([_kpi("VALUE", value, "eur"),
                             _pair("DAY", q["day_pct"], "pct+:2", q["day_pnl"]),
                             _pair("TOTAL", a["simple_roi"], "pct+", a["total_pnl"]),          # ROI and total P&L
                             _kpi(VS, _vs_headline(q, d), "pp+", PUB)],
                            [_pair("YTD", cur.get("growth"), "pct+", cur.get("gain")),
                             _kpi("YTD TWR", cur.get("twr"), "pct+", PUB),
                             _kpi("XIRR /YR", a["mwr"] * 100 if a["mwr"] is not None else None, "pct+", PUB),
                             _kpi("REALIZED", a["realized"], "eur+"),
                             _kpi("UNREALIZED", a["unrealized"], "eur+")],
                            [_kpi("INVESTED", a["gross_deposits"], "eur"),
                             _kpi("DIVIDENDS", a["dividends"], "eur+"),
                             _kpi("NET INVESTED", a["net_invested"], "eur"),
                             _kpi("COST BASIS", a["net_cost_basis"], "eur"),
                             _kpi("BONUS", a["bonus"], "eur+"),
                             _kpi("INTEREST", a["interest"], "eur+")]),
            "years": [{"label": str(y["year"]), "v": _num(y["growth"]), "v2": _num(y["twr"]), "first": _num(y["first"]),
                       "end": _num(y["end"]), "gain": _num(y["gain"]), "fmt": "pct+", "vis": PUB} for y in years]}


def _vs_headline(q: dict, d: dict) -> float | None:
    """Your ROI less the HEADLINE benchmark's on the same cash flows, in pp: the ROI chart's two lines at today (the
    live point included) — the world index fund, the alternative every pick is measured against."""
    s = (d.get("bm_series") or {}).get(HEADLINE)
    you = q["acct"]["simple_roi"]
    if s is None or s.empty or you is None:
        return None
    today = date.fromisoformat(q["as_of"][:10]) if q.get("as_of") else date.today()
    live = _live_points(q, d, today) if "hold" in d else {}
    bm = _at(s, today, live.get(dict(BENCH)[HEADLINE], (None,))[0])
    return you - float(bm.iloc[-1])


def _risk(q: dict, d: dict) -> dict:
    m = d["metrics"] or {}
    value = _live_value(q)

    def eur(pct):    # a 1-day % of the daily ROI path in today's money, like RISK's VaR95 1D €
        return pct / 100 * value if pct is not None else None
    # six columns like SUMMARY, sized the same way: the headline risk big, the day statistics small; each loss in
    # % and € one cell (_pair)
    return {"id": "risk", "n": 2, "title": "RISK", "type": "kpi", "span": 6, "vis": PUB, "kcols": 6,
            "context": {"text": f"DAILY · {m.get('n_trading_days', 0)}D", "vis": PUB},
            "items": _tiers([_kpi("VOL", m.get("volatility"), "pct", PUB),
                             _kpi("SHARPE", m.get("sharpe"), "num:2", PUB),
                             _kpi("BETA SPX", m.get("beta"), "num:2", PUB),
                             _kpi("ALPHA", m.get("alpha"), "pct+", PUB),
                             _pair("CUR DD", m.get("current_drawdown"), "pct+", m.get("current_drawdown_eur"))],
                            [_pair("MAX DD", m.get("max_drawdown"), "pct+", m.get("max_drawdown_eur")),
                             _pair("VaR95", m.get("var_95"), "pct+:2", eur(m.get("var_95"))),
                             _pair("CVaR95", m.get("cvar_95"), "pct+:2", eur(m.get("cvar_95")))],
                            [_kpi("SORTINO", m.get("sortino"), "num:2", PUB),
                             _kpi("INFO RATIO", m.get("info_ratio"), "num:2", PUB),
                             _kpi("TRACK ERR", m.get("tracking_error"), "pct", PUB),
                             _kpi("WORST DAY", m.get("worst_day"), "pct+:2", PUB),
                             _kpi("BEST DAY", m.get("best_day"), "pct+:2", PUB),
                             _kpi("UP DAYS", m.get("win_rate"), "pct", PUB)])}


def _pair(k: str, pct, fmt: str, eur) -> dict:
    """One figure in € and % — one cell, two columns wide (web kpi.js / tui kpi_lines `eur`). The % is public; the €
    rides in `eur`, a key the redactor's allow-list drops, so the public build shows the % alone in one column."""
    return {**_kpi(k, pct, fmt, PUB), "eur": _num(eur)}


def _tiers(big: list, mid: list, small: list) -> list:
    """KPIs by use: the ones read first `size` big, the background small (web kpi.js / tui kpi_lines)."""
    return [{**i, "size": "big"} for i in big] + mid + [{**i, "size": "small"} for i in small]


def _name(q: dict, t: str) -> str:
    return (q.get("ident") or {}).get(t, {}).get("name") or t


def _labels(q: dict, kind: str) -> dict[str, str]:
    return {t: r[kind] for t, r in (q.get("ident") or {}).items()}


def _splits(q: dict, key: str) -> dict[str, dict[str, float]]:
    """A fund's look-through weights by "sectors" or "countries" (identity), for the lines that have them."""
    return {t: r[key] for t, r in (q.get("ident") or {}).items() if r.get(key)}


def _period_moves(q: dict, d: dict, today: date) -> dict[str, dict[str, tuple[float, float]]]:
    """{period: {ticker: (gain €, base €)}}: each line's money over the period by the ROI chart's window formula
    (ranges.windowRoi) — value now − value at the close before the period + its sales and dividends since − its buys
    since, over the value then plus those buys. Summed over every line it is the portfolio's own window ROI (the ROI
    chart's YOU). No close before the period (a younger book): everything counts, the ROI itself."""
    av = d["asset_values"]
    roi = d["roi_series"]
    if today.weekday() >= 5 and not roi.empty:   # the ROI chart's last point: today, or a weekend's last session
        today = min(roi.index[-1].date(), today)
    idx = av["__total__"].index if isinstance(av.get("__total__"), pd.Series) else pd.DatetimeIndex([])
    now = {p["ticker"]: p["position_value"] for p in q["positions"]}
    flows = [(pd.Timestamp(t["date"]), t["ticker"], -t["price"] if t["action"] == "buy" else t["price"], t["action"] == "buy")
             for t in q["txns"] if t["action"] in ("buy", "sell")]
    flows += [(pd.Timestamp(x["date"]), x["ticker"], x["eur"], False) for x in q["dividends"]]
    out = {}
    for name, _, days in PERIODS:
        start = pd.Timestamp(date(today.year, 1, 1) if days is None else today - timedelta(days=days))
        before = idx[idx < start] if days != 0 else idx[:0]      # ALL: no close before it, everything counts
        base_day = before[-1] if len(before) else None
        moves = {}
        for t, s in av.items():
            if t.startswith("__") or not isinstance(s, pd.Series):
                continue
            v0 = float(s.loc[base_day]) if base_day is not None and pd.notna(s.loc[base_day]) else 0.0
            cash = buys = 0.0
            for when, tk, eur, buy in flows:
                if tk == t and (base_day is None or when > base_day):
                    cash += eur
                    buys += -eur if buy else 0.0
            moves[t] = (now.get(t, 0.0) - v0 + cash, v0 + buys)
        out[name] = moves
    return out


def _positions(q: dict, d: dict) -> dict:
    quotes, positions = q["quotes"], q["positions"]
    value_sum = sum(p["position_value"] for p in positions)
    flagged = set(q["stale"]) | set(q["missing"])
    today = date.fromisoformat(q["as_of"][:10]) if q.get("as_of") else date.today()
    moves = _period_moves(q, d, today)

    def period(t: str) -> dict:
        row = {}
        for name, k, _ in PERIODS:
            gain, base = moves[name].get(t, (0.0, 0.0))
            row[k], row[k + "e"] = (_num(gain / base * 100), _num(gain)) if base > 0 else (None, None)
        return row
    rows = []
    for p in positions:
        t = p["ticker"]
        qt = quotes.get(t) or {}
        last, prev = qt.get("price"), qt.get("prev_close")
        row = {"tkr": t, "name": _name(q, t), "shrs": _num(p["shares"]),
               "avg": _num(p["avg_cost"]), "last": _num(last),
               "day": _num((last / prev - 1) * 100) if last and prev else None,
               "daye": _num(p["shares"] * (last - prev)) if last and prev else None,   # as snapshot.marked's day_pnl
               "value": _num(p["position_value"]),
               "wt": _num(p["position_value"] / value_sum * 100) if value_sum else None,
               "pnl": _num(p["unrealized_pnl"]), "pnlp": _num(p["unrealized_pct"]),
               "p1y": _spark(d["history"], t), **period(t)}
        if t in flagged:
            row["_stale"] = True
        rows.append(row)
    held = {p["ticker"] for p in positions}
    for t, r in sorted(q["realized"].items()):
        if t in held:
            continue
        cost = r["proceeds"] - r["pnl_eur"]
        rows.append({"tkr": t, "name": _name(q, t), "shrs": 0.0, "avg": None, "last": None,
                     "day": None, "daye": None, "value": 0.0, "wt": 0.0, "pnl": _num(r["pnl_eur"]),
                     "pnlp": _num(r["pnl_eur"] / cost * 100) if cost > 0 else None,
                     "p1y": None, "_closed": True, **period(t)})
    unreal = sum(p["unrealized_pnl"] for p in positions)
    cost = sum(p["cost_basis"] for p in positions)
    total = {"tkr": "TOTAL", "day": _num(q["day_pct"]), "daye": _num(q["day_pnl"]), "value": _num(value_sum), "wt": 100.0,
             "pnl": _num(unreal), "pnlp": _num(unreal / cost * 100) if cost else None}
    for name, k, _ in PERIODS:                 # every line, closed ones too: the portfolio's window ROI
        gain, base = (sum(v) for v in zip((0.0, 0.0), *moves[name].values()))
        total[k], total[k + "e"] = (_num(gain / base * 100), _num(gain)) if base > 0 else (None, None)
    return {"id": "positions", "n": 3, "title": "POSITIONS", "type": "table", "span": 7,
            "vis": PUB, "key": "tkr", "sort": ["wt", "desc"], "drives": "book",
            "picks": RANGES, "pick": "YTD",   # linked to the ROI chart's range (app.js linkPeriod): its default   # chips: which period's % / € pair shows
            "context": {"text": f"{len(positions)} OPEN", "vis": PUB},
            "cols": _pos_cols(q), "rows": rows, "total": total}


def _at(s: pd.Series | None, day: date, v) -> pd.Series | None:
    """`s` with its point on `day` set to `v` (added after its last date when absent); `s` itself when v is None."""
    if s is None or v is None:
        return s
    s = s.copy()
    s.loc[pd.Timestamp(day)] = v
    return s.sort_index()


def _live_value(q: dict) -> float:
    """The holdings at live quotes: the sum of the displayed (cent-rounded) position values, so the VALUE KPI
    equals the table total."""
    return sum(p["position_value"] for p in q["positions"])


def _live_points(q: dict, d: dict, today: date) -> dict[str, tuple[float, float | None]]:
    """{line: (ROI %, time-weighted growth)} of each ROI line today, marked to live quotes — the daily part
    only moves when it is refreshed (12 h). YOU: the ROI KPI (the chart's formula on the live value) and the
    live step year_returns ends YTD TWR with; a benchmark: analytics.bench_live on its live quote, left out
    without a good one (failed, stale, or older than its walk's last close) — its line keeps the daily
    point. {} on a weekend: the chart has business days only, and the quotes are Friday's closes."""
    if today.weekday() >= 5:
        return {}
    tday, twr = pd.Timestamp(today), d.get("twr")
    before = twr[twr.index < tday] if twr is not None else None
    step = live_step(d["hold"], q["txns"], q["dividends"], _live_value(q), today)
    you_twr = float(before.iloc[-1]) * step if before is not None and len(before) and step is not None else None
    out = {"YOU": (q["acct"]["simple_roi"], you_twr)}
    quotes = q.get("bench") or {}
    fx = (quotes.get(snapshot.BENCH_FX) or {}).get("price")
    for name, short in BENCH:
        st = (d["asset_values"].get("__bmlast__") or {}).get(name)
        quote = quotes.get(st["ticker"]) if st else None
        if quote is None or quote["date"] < st["day"]:
            continue
        marked = bench_live(st, q["txns"], quote["price"], fx, today)
        if marked is not None:
            out[short] = marked
    return out


def _roi(q: dict, d: dict) -> dict:
    roi, bms = d["roi_series"], d["bm_series"]
    out = {"id": "roi", "n": 5, "title": "ROI vs SAME CASH ELSEWHERE", "type": "chart", "span": 12,
           "vis": PUB, "context": {"text": "CASH-FLOW MATCHED", "vis": PUB}, "yfmt": "pct+",
           "legend": "rank", "ranges": RANGES, "range": "YTD", "x": [], "series": []}
    if roi.empty:
        return out
    # `twr`: each line's time-weighted growth of 1 € (money moves taken out of their days), which the
    # chart's TWR view rebases to 0 at the window's start. Not a public key (redact drops it): next
    # to the ROI line it would give away when, and how much, money was added. Absent in a part
    # computed before it existed — TWR is then simply not offered.
    twr = {"YOU": d.get("twr"), **{short: (d["asset_values"].get("__twr__") or {}).get(name) for name, short in BENCH}}
    # today's point of every line at live quotes: replaced, or added when the daily part ended before today —
    # "today" being the quotes' own day, so a quote part from yesterday is never drawn on today's date
    today = date.fromisoformat(q["as_of"][:10]) if q.get("as_of") else date.today()
    live = _live_points(q, d, today) if "hold" in d else {}
    roi = _at(roi, today, live.get("YOU", (None,))[0])
    bms = {name: _at(bms.get(name), today, live.get(short, (None,))[0]) for name, short in BENCH}
    twr = {k: _at(s, today, live.get(k, (None, None))[1]) for k, s in twr.items()}
    idx = _thin_index(roi.index)

    def line(name, role, s):
        ln = {"name": name, "role": role, "kind": "line", "vis": PUB, "y": [_num(v) for v in s.reindex(idx)]}
        if twr.get(name) is not None:
            # 4 decimals: a TWR value within 0.01 pp (the legend shows 0.1), at 7 bytes a point —
            # the payload stays < 300 KB
            ln["twr"] = [_num(round(v, 4)) for v in twr[name].reindex(idx)]
        return ln

    series = [line("YOU", "primary", roi)]
    for name, short in BENCH:
        s = bms.get(name)
        if s is not None and not s.empty:
            series.append({**line(short, "bench", s), "color": BENCH_COLOR[short]})
    # A window's ROI (1M … 1Y, dragged — drawn by the browser) is the ROI formula on the window: it needs the
    # money put in to each point (`inv`, every line's: a benchmark buys with yours, on the same days) and your
    # sales and dividends (`cash`). Same day mapping as the walk (daily_flows); private keys — they tell when
    # and how much money moved, so the public view drops them.
    flows = daily_flows(q["txns"], q["dividends"], roi.index)
    series[0]["cash"] = [_num(round(v, 2)) for v in (flows["sell"] + flows["dividend"]).cumsum().reindex(idx)]
    out.update(x=_epoch(idx), series=series, inv=[_num(round(v, 2)) for v in flows["buy"].cumsum().reindex(idx)])
    rows = _rows(q, d, roi.index, idx, today if live else None)
    if rows:
        out.update(follows="positions", series_by_key=rows)
    return out


def _rows(q: dict, d: dict, full: pd.DatetimeIndex, idx: pd.DatetimeIndex, today: date | None) -> dict:
    """{ticker: block}: the ROI chart's line for the POSITIONS cursor row (`follows`), drawn first, beside YOU and the
    benchmarks — the line's ROI on its own money: its value plus its sales and dividends, over its buys. Its own money
    in and out travels as its changes (`money`: [index, in, out], ranges.expandAt makes the `inv` / `cash` windowRoi and
    windowMwr read), its `twr` beside it, so a window reads what POSITIONS' period columns read (_period_moves: the same
    formula). Today: the position at live quotes (`today`; None on a weekend). From its first buy (`at`); private.
    `toggle`: one legend switch for whichever row is drawn — hidden, it stays hidden as the cursor moves."""
    now = {p["ticker"]: p["position_value"] for p in q["positions"]}
    out = {}
    for t, v in d["asset_values"].items():
        if t.startswith("__") or not isinstance(v, pd.Series):
            continue
        txns = [x for x in q["txns"] if x["ticker"] == t]
        divs = [x for x in q["dividends"] if x["ticker"] == t]
        v = (_at(v, today, now.get(t, 0.0)) if today else v).reindex(full).fillna(0.0)
        f = daily_flows(txns, divs, full)
        inv, cash = f["buy"].cumsum(), (f["sell"] + f["dividend"]).cumsum()
        roi = ((v + cash) / inv.where(inv > 0) - 1) * 100
        twr = twr_index(v, txns, divs)
        inv, cash, roi, twr = (s.reindex(idx) for s in (inv, cash, roi, twr))
        held = [k for k, i in enumerate(inv) if i > 0]
        if not held:
            continue
        at, money = held[0], []
        for k in range(at, len(idx)):
            m = [round(float(inv.iloc[k]), 2), round(float(cash.iloc[k]), 2)]
            if not money or money[-1][1:] != m:
                money.append([k, *m])
        out[t] = {"series": [{"name": t, "role": "row", "toggle": "ROW", "color": ROW_COLOR, "kind": "line", "at": at,
                              "y": [_num(round(x, 2)) for x in roi.iloc[at:]],
                              "twr": [_num(round(x, 4)) for x in twr.iloc[at:]], "money": money}]}
    return out


def _accounting(a: dict) -> dict:
    def line(label, v, fmt="eur", op="", strong=False):
        return {"label": label, "v": _num(v), "fmt": fmt, "op": op, "strong": strong, "vis": PRIV}
    sep = {"sep": True, "vis": PRIV}
    return {"id": "accounting", "n": 6, "title": "ACCOUNTING", "type": "ledger", "span": 3, "vis": PRIV,
            "lines": [line("Gross deposits", a["gross_deposits"]),
                      line("Cash returned", a["cash_returned"], op="−"),
                      line("Net invested", a["net_invested"], op="=", strong=True), sep,
                      line("Net cost basis", a["net_cost_basis"]),
                      line("Unrealized", a["unrealized"], "eur+", "+"),
                      line("Market value", a["current_value"], op="=", strong=True), sep,
                      line("Realized", a["realized"], "eur+"),
                      line("Dividends (net)", a["dividends"], "eur+", "+"),
                      line("Bonus", a["bonus"], "eur+", "+"),
                      line("Unrealized", a["unrealized"], "eur+", "+"),
                      line("Total P&L", a["total_pnl"], "eur+", "=", True), sep,
                      line("Dividends due (not yet paid)", a.get("dividends_due", 0.0), "eur+"),
                      line("Interest on cash (not in ROI)", a["interest"], "eur+")]}


_STATUS = {"UPCOMING": "NEXT", "DUE": "DUE", "PAID": "PAID"}


def _dividends(q: dict) -> dict:
    """Your dividends with ex date, pay date and net (portfolio.dividends): the next ones (Yahoo's calendar), the
    due ones (ex date passed, money not yet in — highlighted) and those paid in the last 12 months. A pay date
    estimated from the line's past gaps reads ~DD MON YY. Private: euro amounts."""
    recs = q.get("dividend_records") or []
    year_ago = (date.today() - timedelta(days=365)).isoformat()
    nxt = sorted((r for r in recs if r["status"] == "UPCOMING"), key=lambda r: r["ex"])
    due = sorted((r for r in recs if r["status"] == "DUE"), key=lambda r: r["date"])
    paid = sorted((r for r in recs if r["status"] == "PAID" and r["date"] >= year_ago), key=lambda r: r["date"],
                  reverse=True)

    def pay(r):
        if not r["pay"]:
            return "—"
        return ("~" if r["pay_est"] else "") + date.fromisoformat(r["pay"]).strftime("%d %b %y").upper()

    rows = [{"i": i, "k": f"{r['ticker']}|{r['ex']}|{r['pay']}|{r['status']}", "tkr": r["ticker"], "ex": r["ex"],
             "pay": pay(r), "shrs": _num(r["shares"]), "ps": _num(r["per_share"]), "net": _num(round(r["net"], 2)),
             "status": _STATUS[r["status"]], **({"_hot": True} if r["status"] == "DUE" else {})}
            for i, r in enumerate(nxt + due + paid)]
    got = sum(r["net"] for r in paid)
    owed = sum(r["net"] for r in due)
    cols = [{"k": "tkr", "label": "TKR", "fmt": "tkr", "vis": PRIV},
            {"k": "ex", "label": "EX", "fmt": "date", "vis": PRIV},
            {"k": "pay", "label": "PAY", "fmt": "tkr", "vis": PRIV},        # its full width, like a date:
            # STATUS stays the one free-text column and takes the width the others leave
            {"k": "shrs", "label": "SHRS", "fmt": "num:4", "vis": PRIV, "align": "r", "lo": True},
            {"k": "ps", "label": "/SH", "fmt": "num:4", "vis": PRIV, "align": "r", "lo": True},
            {"k": "net", "label": "NET €", "fmt": "eur+", "vis": PRIV, "align": "r"},
            {"k": "status", "label": "", "fmt": "text", "vis": PRIV}]
    return {"id": "dividends", "n": 9, "title": "DIVIDENDS", "type": "table", "span": 3, "vis": PRIV,
            "key": "k", "sort": ["i", "asc"], "cols": cols, "rows": rows, "empty": "NO DIVIDENDS YET",
            "context": {"text": f"12M €{got:,.2f}" + (f" · DUE €{owed:,.2f}" if due else ""), "vis": PRIV}}


def _parts_text(parts) -> str:
    """'SAP.DE 20.7 · IWDA.AS 5.3*' — each position's share of the book in this bucket (* = via ETF)."""
    return " · ".join(f"{tk} {w * 100:.1f}{'*' if via else ''}" for tk, w, via in parts if w >= 0.0005)


def _allocation(q: dict) -> dict:
    """Compact view: top-6 sectors + Other. Maximized (Alt+4): every sector and country with the
    positions behind it, plus region totals — percentages of the book only (public)."""
    pos = q["positions"]
    total = sum(p["position_value"] for p in pos)
    weights = {p["ticker"]: p["position_value"] / total for p in pos} if total > 0 else {}
    sectors = exposure_breakdown(weights, "sector", _labels(q, "sector"), _splits(q, "sectors")) if weights else []
    countries = exposure_breakdown(weights, "country", _labels(q, "country"), _splits(q, "countries")) if weights else []
    held = [r for r in sectors if r["w"] > 0]
    items = [{"label": r["label"], "v": _num(r["w"] * 100), "fmt": "pct", "vis": PUB} for r in held[:6]]
    if held[6:]:
        items.append({"label": f"Other ({len(held) - 6})", "v": _num(sum(r["w"] for r in held[6:]) * 100),
                      "fmt": "pct", "vis": PUB})

    def rows(breakdown):
        return [{"label": r["label"], "v": _num(r["w"] * 100), "fmt": "pct", "text": _parts_text(r["parts"]),
                 "vis": PUB} for r in breakdown]

    return {"id": "allocation", "n": 7, "title": "ALLOCATION", "type": "bars", "span": 3, "vis": PUB,
            "context": {"text": "SECTOR · ETF LOOK-THROUGH · ALT+4 DETAIL", "vis": PUB}, "items": items,
            "sectors": rows(sectors), "countries": rows(countries),
            "regions": [{"label": r["label"], "v": _num(r["w"] * 100), "fmt": "pct", "vis": PUB}
                        for r in region_totals(countries)]}


def _activity(q: dict) -> dict:
    tx = sorted(q["txns"], key=lambda t: t["date"], reverse=True)[:10]
    return {"id": "activity", "n": 8, "title": "ACTIVITY", "type": "table", "span": 3, "vis": PRIV,
            "key": "i", "sort": ["date", "desc"], "context": {"text": "LAST 10 TRADES", "vis": PRIV},
            "cols": [{"k": "date", "label": "DATE", "fmt": "date", "vis": PRIV},
                     {"k": "side", "label": "SIDE", "fmt": "side", "vis": PRIV},
                     {"k": "tkr", "label": "TKR", "fmt": "tkr", "vis": PRIV},
                     {"k": "shrs", "label": "SHRS", "fmt": "num:4", "vis": PRIV, "align": "r"},
                     {"k": "amt", "label": "AMOUNT", "fmt": "eur", "vis": PRIV, "align": "r"}],
            "rows": [{"i": f"{t['date']}|{t['ticker']}|{n}", "date": t["date"], "side": t["action"].upper(),
                      "tkr": t["ticker"], "shrs": _num(t["shares"]), "amt": _num(t["price"])}
                     for n, t in enumerate(tx)]}


# ── assemble ─────────────────────────────────────────────────────────────────

def assemble(parts: dict, meta: dict) -> dict:
    q, d = parts["quote"], parts["daily"]
    first = min((t["date"] for t in q["txns"]), default=None)
    since = date.fromisoformat(first).strftime("%d %b %y").upper() if first else "—"
    stale = {t: q["stale"].get(t) for t in sorted(set(q["stale"]) | set(q["missing"]))}
    return {"screen": "PORT", "title": "Portfolio Monitor",
            "context": {"text": f"{len(q['positions'])} POS · EUR · SINCE {since}", "vis": PUB},
            "meta": {**meta, "as_of": q["as_of"], "stale": stale, "warn": q.get("warn") or []},
            "help": help_entries(),
            # compact: SUMMARY | RISK · POSITIONS | the book's detail (one panel, chips) · the ROI chart across
            # the bottom, all the height left
            "panels": [_summary(q, d), _risk(q, d), _positions(q, d), _book(q, d), _roi(q, d)]}


def _book(q: dict, d: dict) -> dict:
    """4) Beside POSITIONS, one panel for the book's detail — ACCOUNTING, ALLOCATION, ACTIVITY, DIVIDENDS — chosen by its
    title's chips: four panels side by side pushed the ROI chart off the window (the cursor row's own line is on the ROI
    chart below, _rows; its price with your trades on SEC). Each view a whole panel under this id and number. `fit`: POSITIONS sets the row's height and a long
    view scrolls in it (terminal.css .panel.fit), so the ROI chart below keeps all the height left."""
    views = {"ACCOUNTING": _accounting(q["acct"]), "ALLOCATION": _allocation(q), "ACTIVITY": _activity(q),
             "DIVIDENDS": _dividends(q)}
    views = {k: {**v, "id": "book", "n": 4, "span": 5, "fit": True, "title": ""} for k, v in views.items()}
    return {"id": "book", "n": 4, "span": 5, "vis": PUB, "picks": list(views), "pick": "ACCOUNTING", "views": views}


SCREEN = Screen(id="PORT", title="Portfolio Monitor", fkey=1, status="live", public=True,
                tiers=("quote", "daily"), deps=DEPS, compute=compute, assemble=assemble,
                needs_portfolio=True, uses_inputs=True)
