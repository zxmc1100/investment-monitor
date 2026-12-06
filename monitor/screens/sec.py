"""SEC — Security: one ticker — quote and 52-week range, your position
and its contribution to portfolio ROI, the price path with your trades, its risk inside the book,
and every trade. Private; parameter = ticker.

params (autocomplete) = every ticker you traded ∪ your watchlist; accepted = those ∪ any live
Trade Republic universe ticker. A name you never traded shows QUOTE, PRICE (real closes) and
price-only RISK, in its listing currency — no MY POSITION, no TRADES; its BETA SPX is against the
S&P 500 in that currency (spx_line). WHERE IT SELLS / WHO BUYS: revenue by area and by major customer as the company
tags them in its latest annual report to the SEC (10-K, 20-F, 40-F; monitor.data.sec), the filer found by ticker or
by the same company's name (a Frankfurt line → its US filer); asked only with settings `sec_user_agent`."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from monitor.alerts import watchlist
from monitor.data import sec as edgar
from monitor.data.buffer import cached_price_history, cached_quotes
from monitor.geo import world
from monitor.portfolio import analytics, riskmodel, snapshot
from monitor.screens.base import Ctx, Screen
from monitor.screens.common import PRICE_KEY, PRIV, RANGES, kpi, num, price_chart
from monitor.screens.identity import identify
from monitor.universe import lookup

DEPS = ("monitor.screens.sec", "monitor.screens.common", "monitor.screens.base",
        "monitor.portfolio.riskmodel", "monitor.portfolio.analytics", "monitor.portfolio.optimizer",
        "monitor.portfolio.snapshot",
        "monitor.portfolio.ledger", "monitor.data.buffer", "monitor.data.yahoo",
        "monitor.data.instruments", "monitor.alerts.watchlist", "monitor.universe.lookup", "monitor.config",
        "monitor.screens.identity", "monitor.data.sec", "monitor.geo.world")


# Euro-denominated exchange suffixes of the TR universe's home tickers (Xetra, the German regional
# floors, Euronext, Milan, Madrid, Vienna, Helsinki, Lisbon, Dublin, Athens).
EUR_SUFFIXES = (".DE", ".F", ".SG", ".BE", ".DU", ".HM", ".HA", ".MU", ".AS", ".PA", ".BR", ".MI", ".MC",
                ".VI", ".HE", ".LS", ".IR", ".AT")


def spx_line(ticker: str) -> str | None:
    """The S&P 500 line a name you never traded is measured against — same currency and session:
    a US home line (no suffix) → ^GSPC; a euro line → CSPX.AS (EUR, as for your book); any other
    listing (.T .HK .L .SW …) → None: BETA shows "—", never a beta across currencies."""
    if "." not in ticker:
        return "^GSPC"
    return snapshot.SPX_PROXY if ticker[ticker.rindex("."):] in EUR_SUFFIXES else None


def _traded(ctx: Ctx) -> set[str]:
    try:
        return {t["ticker"] for t in snapshot.load_book(ctx.portfolio_csv)["transactions"]}
    except (FileNotFoundError, ValueError):          # no ledger yet, or one that cannot be read (CSVError):
        return set()                                 # the registry and the palette still answer


def params(ctx: Ctx) -> list[str]:
    return sorted(_traded(ctx) | set(watchlist.tickers(ctx.watchlist)))


def accept(ctx: Ctx, param: str) -> bool:
    return param in params(ctx) or lookup.is_tradeable(param)


def _name(t: str, ctx: Ctx) -> str:
    """Settings / built-in name → your watchlist's → the TR universe's → Yahoo's → the ticker."""
    watched = {w["ticker"]: w["name"] for w in watchlist.load(ctx.watchlist)}
    return identify([t], buffer_dir=ctx.buffer_dir, names=watched, need=("name",))[t]["name"]


def _history(t: str, ctx: Ctx, adjusted: bool = True) -> pd.Series:
    """5y closes: real (adjusted=False) for anything shown as a price, dividend-adjusted (total
    return) for vol, beta and drawdown."""
    h = cached_price_history([t], period="5y", force=ctx.force, buffer_dir=ctx.buffer_dir, adjusted=adjusted)
    return h[t].dropna() if t in h.columns else pd.Series(dtype=float)


def compute(tier: str, ctx: Ctx, param: str) -> dict:
    traded = param in _traded(ctx)
    book = snapshot.load_book(ctx.portfolio_csv) if traded else None
    if tier == "quote":
        quotes, stale, _ = cached_quotes([param], force=ctx.force, buffer_dir=ctx.buffer_dir)
        out = {"quote": quotes.get(param), "name": _name(param, ctx), "txns": [], "positions": [],
               "stale": param in stale or param in snapshot.old_bars({param: quotes.get(param)})}
        if traded:
            q = snapshot.quote_tier(book, force=False, buffer_dir=ctx.buffer_dir)
            txns = [t for t in book["transactions"] if t["ticker"] == param]
            divs = [d for d in q["dividends"] if d["ticker"] == param]
            out.update(positions=q["positions"], acct=q["acct"], realized=book["realized"].get(param),
                       dividends=sum(d["eur"] for d in divs),
                       bonus=sum(t["price"] for t in txns if t["action"] == "bonus"), txns=txns,
                       mwr=_mwr(txns, divs, sum(p["position_value"] for p in q["positions"] if p["ticker"] == param)))
        return out
    if tier == "daily":
        model = None
        if traded:
            try:
                model = riskmodel.build_model(**snapshot.risk_inputs(book, force=False, buffer_dir=ctx.buffer_dir))
            except ValueError:
                model = None
        line = snapshot.SPX_PROXY if traded else spx_line(param)       # your book: the EUR proxy, as RISK
        spx = (cached_price_history([line], period="5y", force=False, buffer_dir=ctx.buffer_dir)
               if line else pd.DataFrame())
        return {"hist": _history(param, ctx, adjusted=False), "hist_tr": _history(param, ctx, adjusted=True),
                "model": model, "spx": spx[line] if line in spx.columns else None, "filing": _filing(param, _name(param, ctx))}
    raise ValueError(f"SEC has no {tier!r} tier")


def _filing(param: str, name: str) -> dict:
    """The SEC filer behind the line — its own ticker (BRK.B is SEC's BRK-B), else the one same company by name
    (lookup.match_name: never a guess) — and its latest annual report's areas and customers; {"error"} when SEC
    cannot be asked, {} when no filer is the company."""
    try:
        tk = edgar.tickers()
        hit = next((tk[t][0] for t in (param.upper(), param.upper().replace(".", "-")) if t in tk), None)
        # by name, one company: its tickers (an ADR beside an OTC line) share one CIK
        cik = hit or lookup.match_name(name, {str(c): title for c, title in tk.values()})
        return edgar.breakdown(int(cik)) or {} if cik else {}
    except edgar.SecUnavailable as e:
        return {"error": str(e).upper()}
    except (OSError, ValueError) as e:                 # SEC down or a filing it cannot read: the rest still draws
        return {"error": f"SEC: {type(e).__name__}"}


def _place(label: str, is_country: bool) -> str:
    return world.countries().get(world.iso3(label) or "", {}).get("name", label) if is_country else label


def _business(f: dict, n: int) -> list[dict]:
    """WHERE IT SELLS · WHO BUYS from the latest annual report, as filed (areas may overlap: never summed)."""
    why = f.get("error") or ("NO SEC FILER IS THIS COMPANY (NO 10-K / 20-F BY TICKER OR NAME)" if not f.get("form") else
                             "NOT TAGGED IN ITS ANNUAL REPORT")
    ctx = {"text": f"{f['form']} FILED {f['filed']} · YEAR TO {f['end']} · AS THE COMPANY TAGS IT · SEC EDGAR"} \
        if f.get("form") else None
    areas = [{"_i": i, "area": _place(a, c), "rev": num(v / 1e6), "pct": num(p)} for i, (a, v, p, c) in
             enumerate(f.get("areas") or [])]
    buyers = [{"_i": i, "who": w, "pct": num(p)} for i, (w, p) in enumerate(f.get("customers") or [])]
    unit = f.get("unit") or ""
    return [{"id": "areas", "n": n, "title": "WHERE IT SELLS", "type": "table", "span": 6, "vis": PRIV, "key": "area",
             "sort": ["_i", "asc"], "rows": areas, "empty": why, **({"context": ctx} if ctx else {}),
             "cols": [{"k": "area", "label": "AREA (AS FILED)", "fmt": "text"},
                      {"k": "rev", "label": f"REVENUE {unit} M".replace("  ", " "), "fmt": "num:0", "align": "r"},
                      {"k": "pct", "label": "% OF REVENUE", "fmt": "num:1", "align": "r"}]},
            {"id": "buyers", "n": n + 1, "title": "WHO BUYS · MAJOR CUSTOMERS", "type": "table", "span": 6, "vis": PRIV,
             "key": "who", "sort": ["_i", "asc"], "rows": buyers, "empty": why if not f.get("form") else
             "NO CUSTOMER NAMED AS A SHARE OF REVENUE",
             "cols": [{"k": "who", "label": "CUSTOMER (AS FILED)", "fmt": "text"},
                      {"k": "pct", "label": "% OF REVENUE", "fmt": "num:1", "align": "r"}]}]


def _mwr(txns: list[dict], divs: list[dict], value: float) -> dict:
    """The line's own money-weighted return: PORT's XIRR (snapshot.accounting) on its flows alone — buys out, sales and
    dividends in, the shares still held at today's value — and the years it ran: first trade to today, or to its last
    flow once closed (a closed line's IRR compounded to today would grow on money long gone)."""
    dates = [date.fromisoformat(f["date"]) for f in (*txns, *divs)]
    if not dates:
        return {"mwr": None, "years": 0.0}
    r = snapshot.accounting(txns, {"realized_pnl": 0.0, "current_value": value}, dividends=divs)["mwr"]
    return {"mwr": r, "years": ((date.today() if value else max(dates)) - min(dates)).days / 365}


def _ret(s: pd.Series, days: int) -> float | None:
    if len(s) < 2:
        return None
    past = s[s.index <= s.index[-1] - pd.Timedelta(days=days)]
    return float(s.iloc[-1] / past.iloc[-1] - 1) * 100 if len(past) else None


def _ytd(s: pd.Series) -> float | None:
    if len(s) < 2:
        return None
    prev = s[s.index.year < s.index[-1].year]
    return float(s.iloc[-1] / prev.iloc[-1] - 1) * 100 if len(prev) else None


def assemble(parts: dict, meta: dict, param: str) -> dict:
    q, d = parts["quote"], parts["daily"]
    pos = next((p for p in q["positions"] if p["ticker"] == param), None)
    name = q.get("name") or param
    if not q["txns"]:                                 # watched / universe name: price-only view
        panels = [{**_quote(q, d["hist"]), "span": 12}, _price(d["hist"], []), _risk(d, None, param),
                  *_business(d.get("filing") or {}, 4)]
        for n, p in enumerate(panels, 1):
            p["n"] = n
        return {"screen": "SEC", "title": f"{param} · {name}",
                "context": {"text": "NOT IN YOUR BOOK · PRICES IN THE LISTING CURRENCY"},
                "meta": meta, "help": [], "panels": panels}
    return {"screen": "SEC", "title": f"{param} · {name}",
            "context": {"text": ("CLOSED POSITION · " if pos is None else "") + f"{len(q['txns'])} TRADES"},
            "meta": meta, "help": [],
            "panels": [_quote(q, d["hist"]), _mine(q, pos, param), _price(d["hist"], q["txns"], pos and pos["avg_cost"]),
                       _risk(d, pos, param), _trades(q["txns"]), *_business(d.get("filing") or {}, 6)]}


def _quote(q, hist) -> dict:
    qt = q["quote"] or {}
    last, prev = qt.get("price"), qt.get("prev_close")
    yr = hist[hist.index >= hist.index[-1] - pd.Timedelta(days=365)] if len(hist) else hist
    lo, hi = (float(yr.min()), float(yr.max())) if len(yr) else (None, None)
    if lo is not None and last:                  # the live price may sit outside lagging daily closes
        lo, hi = min(lo, last), max(hi, last)
    pos52 = (last - lo) / (hi - lo) * 100 if last and lo is not None and hi and hi > lo else None
    return {"id": "quote", "n": 1, "title": "QUOTE", "type": "kpi", "span": 6, "vis": PRIV,
            "context": {"text": "STALE QUOTE — LAST GOOD PRICE" if q["stale"] else ""},
            "items": [kpi("LAST", last, "num:2"), kpi("DAY %", (last / prev - 1) * 100 if last and prev else None, "pct+:2"),
                      kpi("BAR", qt.get("date"), "date"),
                      kpi("52W LOW", lo, "num:2"), kpi("52W HIGH", hi, "num:2"), kpi("52W POS", pos52, "pct"),
                      kpi("1M", _ret(hist, 30), "pct+"), kpi("3M", _ret(hist, 91), "pct+"),
                      kpi("YTD", _ytd(hist), "pct+"), kpi("1Y", _ret(hist, 365), "pct+")]}


def _mine(q, pos, param) -> dict:
    realized = (q["realized"] or {}).get("pnl_eur", 0.0)
    gross = q["acct"]["gross_deposits"]
    div = q["dividends"]
    # bonus shares sit in the cost basis but cost nothing: their value is gain, as in total P&L
    total_pnl = (pos["unrealized_pnl"] if pos else 0.0) + realized + div + q.get("bonus", 0.0)
    contrib = total_pnl / gross * 100 if gross else None
    # the line's money-weighted return (_mwr), annual over a year or more; under one, over the period — GIPS never
    # annualizes a return of less than a year (a 10 % month would read 214 % a year)
    m = q.get("mwr") or {}
    r, years = m.get("mwr"), m.get("years", 0.0)
    ret = (kpi("XIRR /YR", r * 100 if r is not None else None, "pct+") if years >= 1
           else kpi("MWR", ((1 + r) ** years - 1) * 100 if r is not None else None, "pct+"))
    if pos is None:
        items = [kpi("REALIZED", realized, "eur+"), kpi("DIVIDENDS (NET)", div, "eur+"),
                 kpi("CONTRIB pp", contrib, "pct+:2"), ret]
    else:
        value_all = sum(p["position_value"] for p in q["positions"])
        items = [kpi("SHRS", pos["shares"], "num:4"), kpi("AVG", pos["avg_cost"], "num:2"),
                 kpi("VALUE", pos["position_value"], "eur"), kpi("P&L €", pos["unrealized_pnl"], "eur+"),
                 kpi("P&L %", pos["unrealized_pct"], "pct+"),
                 kpi("WEIGHT", pos["position_value"] / value_all * 100 if value_all else None, "pct"),
                 kpi("REALIZED", realized, "eur+"), kpi("DIVIDENDS (NET)", div, "eur+"),
                 kpi("CONTRIB pp", contrib, "pct+:2"), ret]
    return {"id": "mine", "n": 2, "title": "MY POSITION", "type": "kpi", "span": 6, "vis": PRIV, "items": items}


def _price(hist, txns, avg=None) -> dict:
    return {"id": "price", "n": 3, "title": "PRICE", "type": "chart", "span": 8, "vis": PRIV, "ranges": RANGES,
            "yfmt": "num", "context": {"text": PRICE_KEY, "vis": PRIV}, **price_chart(hist, txns, avg)}


def _risk(d, pos, param) -> dict:
    """PORT's RISK figures for this one line, over its last year of total-return closes (a dividend is not a
    loss) — the same compute_quant_metrics, the S&P 500 in the line's currency. A position you hold adds each
    loss in euros (VaR / CVaR: today's value × the day's %; CUR DD: your shares now vs their worth at the 1Y
    high) and its place in the book."""
    hist, m = d["hist_tr"], d["model"]
    yr = hist[hist.index >= hist.index[-1] - pd.Timedelta(days=365)] if len(hist) else hist
    r = yr.pct_change().dropna()
    vol = float(r.std() * np.sqrt(252) * 100) if len(r) > 20 else None
    dd = (yr / yr.cummax() - 1) * 100
    mdd, cur = (float(dd.min()), float(dd.iloc[-1])) if len(dd) else (None, None)
    spx = d["spx"]
    bench = (spx.dropna() / spx.dropna().iloc[0] - 1) * 100 if spx is not None and spx.notna().any() else None
    q = analytics.compute_quant_metrics((yr / yr.iloc[0] - 1) * 100, bench) if len(r) > 20 else {}   # takes ROI %
    value = pos["position_value"] if pos is not None else None

    def item(k, v, fmt, size=None, eur=None):
        it = kpi(k, v, fmt)
        if size:
            it["size"] = size
        if value is not None and eur is not None:        # € (%) in one cell two columns wide, as on PORT
            it["eur"] = num(eur)
        return it

    def at_value(pct):
        return pct / 100 * value if pct is not None and value is not None else None
    items = [item("VOL 1Y", vol, "pct", "big"), item("SHARPE", q.get("sharpe"), "num:2", "big"),
             item("BETA SPX", riskmodel.beta_of(hist, spx), "num:2", "big"),
             item("ALPHA", q.get("alpha"), "pct+", "big"),
             item("CUR DD", cur, "pct+", "big", value * cur / (100 + cur) if value is not None and cur is not None
                  else None),
             item("MAX DD 1Y", mdd, "pct+", "big"), item("SORTINO", q.get("sortino"), "num:2"),
             item("VaR95", q.get("var_95"), "pct+:2", eur=at_value(q.get("var_95"))),
             item("CVaR95", q.get("cvar_95"), "pct+:2", eur=at_value(q.get("cvar_95"))),
             item("INFO RATIO", q.get("info_ratio"), "num:2", "small"),
             item("TRACK ERR", q.get("tracking_error"), "pct", "small"),
             item("WORST DAY", q.get("worst_day"), "pct+:2", "small"),
             item("BEST DAY", q.get("best_day"), "pct+:2", "small"),
             item("UP DAYS", q.get("win_rate"), "pct", "small")]
    if pos is not None and m is not None and param in m.universe:
        i = m.universe.index(param)
        others = m.corr[param].drop(param).sort_values(ascending=False).head(3)
        items += [kpi("RISK %", m.risk_contrib[i] * 100, "pct"), kpi("CAPITAL %", m.cur_w[i] * 100, "pct"),
                  {**kpi("TOP CORR", ", ".join(f"{t} {v:.2f}" for t, v in others.items()), "text"), "wide": True}]
    return {"id": "risk", "n": 4, "title": "RISK", "type": "kpi", "span": 4, "vis": PRIV,
            "context": {"text": f"DAILY · 1Y · {len(r)}D"}, "items": items}


def _trades(txns) -> dict:
    rows = [{"i": f"{t['date']}|{n}", "date": t["date"], "side": t["action"].upper(), "shrs": num(t["shares"]),
             "pps": num(t["pps"]), "amt": num(t["price"])}
            for n, t in enumerate(sorted(txns, key=lambda t: t["date"]))]
    cols = [{"k": "date", "label": "DATE", "fmt": "date"}, {"k": "side", "label": "SIDE", "fmt": "side"},
            {"k": "shrs", "label": "SHRS", "fmt": "num:4", "align": "r"},
            {"k": "pps", "label": "PRICE", "fmt": "num:2", "align": "r"},
            {"k": "amt", "label": "AMOUNT", "fmt": "eur", "align": "r"}]
    return {"id": "trades", "n": 5, "title": "TRADES", "type": "table", "span": 12, "vis": PRIV,
            "key": "i", "sort": ["date", "desc"], "cols": cols, "rows": rows}


SCREEN = Screen(id="SEC", title="Security", fkey=None, status="live", public=False,
                tiers=("quote", "daily"), deps=DEPS, compute=compute, assemble=assemble, params=params,
                accept=accept, uses_inputs=True)
