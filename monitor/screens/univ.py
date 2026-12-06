"""UNIV <ISO> — the broker universe of one country: every live name whose home it is (GEO's UNIVERSE view shows only
the most traded few; Enter on GEO's COUNTRIES opens this), most median € turnover first, Enter → SEC, and beside
them what GEO's sources state about the country (local/geo/facts.json, each fact with its source and date).
MINE = HELD / WATCHED (your line by ticker or the same company's name: a held NVD.F is NVIDIA's NVDA here); WATCH
alone adds the cursor's row to the watchlist. Private; parameter = ISO-3 country code (any map country)."""
from __future__ import annotations

import json

from monitor import config
from monitor.alerts import watchlist
from monitor.geo import model as geo, sources, world
from monitor.portfolio import snapshot
from monitor.screens.base import Ctx, Screen
from monitor.screens import geo as geo_screen
from monitor.screens.common import PRIV, num
from monitor.screens.identity import identify
from monitor.universe import lookup

DEPS = ("monitor.screens.univ", "monitor.screens.common", "monitor.screens.base", "monitor.universe.lookup",
        "monitor.geo.model", "monitor.geo.sources", "monitor.geo.world", "monitor.config", "monitor.alerts.watchlist",
        "monitor.portfolio.snapshot", "monitor.screens.identity", "monitor.screens.geo", "monitor.portfolio.meta")
NAMES_BYTES = 240_000          # the names' share of the payload (< 300 KB): a display limit, labelled
COLS = [{"k": "mine", "label": "MINE", "fmt": "badge", "vis": PRIV},
        {"k": "tkr", "label": "TICKER", "fmt": "tkr", "vis": PRIV},
        {"k": "name", "label": "NAME", "fmt": "text", "vis": PRIV},
        {"k": "sector", "label": "SECTOR", "fmt": "text", "vis": PRIV},
        {"k": "turn", "label": "€M/DAY", "fmt": "num:1", "vis": PRIV, "align": "r"},
        {"k": "bps", "label": "SPREAD BPS", "fmt": "num:0", "vis": PRIV, "align": "r", "lo": True},
        # the ISIN's country when it is another (not an ADR / offshore registry): the broker list may misplace it
        {"k": "isin", "label": "ISIN", "fmt": "text", "vis": PRIV, "lo": True}]
FACT_COLS = [{"k": "fact", "label": "FACT", "fmt": "text", "vis": PRIV},
             {"k": "value", "label": "WHAT THE SOURCE STATES", "fmt": "text", "vis": PRIV},
             {"k": "src", "label": "SOURCE", "fmt": "badge", "vis": PRIV}]


def _names(iso: str) -> list[dict]:
    try:
        df = lookup.load_universe()
    except Exception:                       # noqa: BLE001 — no universe files yet
        return []
    live = df[df["live"]] if "live" in df else df
    live = live[[geo_screen.home(t, c) == iso for t, c in zip(live["ticker"], live["country"])]]
    return [{"tkr": r.ticker, "name": r.name, "isin": geo_screen.isin_elsewhere(getattr(r, "isin", None), iso),
             "sector": r.sector if isinstance(r.sector, str) and r.sector not in ("", "—") else None,
             "turn": None if num(r.med_turnover) is None else round(float(r.med_turnover) / 1e6, 1),
             "bps": None if num(r.spread_bps) is None else round(float(r.spread_bps))}
            for r in live.sort_values("med_turnover", ascending=False, na_position="last").itertuples()]


def _mine(ctx: Ctx | None) -> tuple[dict[str, str], dict[str, str]]:
    """({ticker: name} you hold, {ticker: name} you watch)."""
    held: dict[str, str] = {}
    try:
        tickers = list(snapshot.load_book(ctx.portfolio_csv)["holdings"]) if ctx and ctx.portfolio_csv else []
        held = {t: r["name"] for t, r in identify(tickers, buffer_dir=ctx.buffer_dir, max_asks=0).items()} if tickers else {}
    except Exception:                       # noqa: BLE001 — no or unreadable trades: nothing marked HELD
        pass
    watched = {w["ticker"]: w.get("name") or "" for w in watchlist.load(ctx.watchlist if ctx else None)}
    return held, watched


def mark(names: list[dict], held: dict[str, str], watched: dict[str, str]) -> list[dict]:
    """MINE on each row: HELD beats WATCHED; the same company by ticker or by name (lookup.match_name, never a guess)."""
    def is_in(r, mine):
        return r["tkr"] in mine or bool(mine and lookup.match_name(r["name"] or "", mine))
    return [{**r, "mine": "HELD"} if is_in(r, held) else {**r, "mine": "WATCHED"} if is_in(r, watched) else r
            for r in names]


def _stamp(ctx: Ctx) -> float | None:
    """A GEO gather (facts.json), a universe refresh or a watchlist change makes it due (trades: uses_inputs)."""
    files = [sources.GEO_DIR / geo.FACTS_FILE, *sorted(config.UNIVERSE_DIR.glob("*.csv")),
             *([ctx.watchlist] if ctx is not None and ctx.watchlist else [])]
    return max((f.stat().st_mtime for f in files if f.exists()), default=None)


def params(ctx: Ctx) -> list[str]:
    return sorted(world.countries())


def accept(ctx: Ctx, param: str) -> bool:
    return param in world.countries()


def compute(tier: str, ctx: Ctx, param: str) -> dict:
    if tier != "daily":
        raise ValueError(f"UNIV has no {tier!r} tier")
    f = geo.facts()
    return {"names": mark(_names(param), *_mine(ctx)), "facts": f["countries"].get(param, {}), "asof": f["asof"]}


def fact_rows(g: dict, asof: dict) -> list[dict]:
    """What GEO's sources state about a country, one row a fact (no score, no threshold)."""
    pct = lambda xs: ", ".join(f"{q} {s:.1f} %" for q, s in xs)
    rng = lambda r, pre: (f"{pre}{r[0]:g} %" if r[0] == r[1] else f"{pre}{r[0]:g}–{r[1]:g} %") if r else None
    t = g.get("us_tariffs") or {}
    rows = [("ARMED CONFLICT ON ITS SOIL", {2: "WAR, 1000+ BATTLE DEATHS/YR", 1: "25–999 BATTLE DEATHS/YR"}.get(g.get("war")),
             f"UCDP {asof.get('ucdp_acd') or ''}"),
            ("A SIDE IN CONFLICT ABROAD", ", ".join(g.get("abroad") or []), "UCDP"),
            ("DEATHS THIS YEAR", f"{g['deaths']:,}" if g.get("deaths") else None, f"UCDP TO {asof.get('ucdp_events') or ''}"),
            ("GROUND HELD AGAINST ITS CLAIM", ", ".join(g.get("contested") or []), "AREAS"),
            ("EU REGIMES", "; ".join(g.get("sanctions") or []), f"EU {asof.get('eu_sanctions') or ''}"),
            ("US OFAC PROGRAMS", ", ".join(g.get("us_sanctions") or []), f"OFAC {asof.get('ofac') or ''}"),
            ("US TARIFF HEADINGS", t and ", ".join(x for x in (str(t["n"]), rng(t.get("add"), "+"),
                                                                rng(t.get("flat"), "FLAT ")) if x),
             f"USITC {asof.get('us_tariffs') or ''}"),
            ("EXPORTS TO", pct(g.get("exports_to") or []), f"COMTRADE {asof.get('trade') or ''}"),
            ("IMPORTS FROM", pct(g.get("imports_from") or []), f"COMTRADE {asof.get('trade') or ''}"),
            ("GPR VS ITS HISTORY", f"{g['gpr_pct']:.0f} %ILE" if g.get("gpr_pct") is not None else None,
             f"GPR {(asof.get('gpr') or '')[:7]}"),
            ("WORLD #1 PRODUCER OF", ", ".join(g.get("top_minerals") or []), f"WMD {asof.get('minerals') or ''}")]
    td = g.get("trade_defence") or {}
    top = lambda xs: " · ".join(f"{q} {k}" for q, k in xs or [])
    rows += [("WTO MEASURES ON ITS GOODS", td.get("on") and f"{td['on']} SINCE 1995 · {top(td.get('who'))}",
              f"WTO TO {asof.get('wto_ad') or ''}"),
             ("ITS OWN WTO MEASURES", td.get("by") and f"{td['by']}{' (AS THE EU)' if td.get('as_eu') else ''} · "
              f"{top(td.get('at'))}", f"WTO TO {asof.get('wto_ad') or ''}")]
    rows += [(f"RETALIATES VS US: {m['action'].upper()}", " · ".join(x for x in (m["rates"], m["since"] and
              f"SINCE {m['since']}", m["state"]) if x), f"ITA {asof.get('us_retaliation') or ''}")
             for m in g.get("retaliation") or []]
    rows += [(f"EXPORTS: {good.upper()}", f"{share:.1f} % OF REPORTED · #{rank}", f"COMTRADE {asof.get('supply') or ''}")
             for good, share, rank in g.get("supply") or []]
    return [{"_i": i, "fact": k, "value": v, "src": s.strip()} for i, (k, v, s) in enumerate(rows) if v]


def assemble(parts: dict, meta: dict, param: str) -> dict:
    d = parts["daily"]
    country = world.countries().get(param, {}).get("name", param)
    names, used, shown = d["names"], 0, []
    for r in names:                         # most traded first, as many as NAMES_BYTES holds (the first always)
        cost = len(json.dumps(r)) + 2
        if shown and used + cost > NAMES_BYTES:
            break
        shown.append({**{k: v for k, v in r.items() if v is not None}, "_i": len(shown)})
        used += cost
    facts = fact_rows(d["facts"], d["asof"])
    head = f"{len(shown)} OF {len(names)}" if len(shown) < len(names) else f"{len(names)}"
    return {"screen": "UNIV", "title": f"Universe · {country}", "meta": meta,
            "context": {"text": f"{country.upper()} · {head} LIVE NAMES IN THE BROKER UNIVERSE · MOST TRADED FIRST",
                        "vis": PRIV},
            "panels": [
                {"id": "facts", "n": 1, "title": f"{param} · WHAT THE SOURCES STATE", "type": "table", "span": 5,
                 "vis": PRIV, "key": "fact", "sort": ["_i", "asc"], "cols": FACT_COLS, "rows": facts, "fit": True,
                 "empty": "NO SOURCE STATES ANYTHING ABOUT IT (GEO: REFRESH)"},
                {"id": "names", "n": 2, "title": "NAMES", "type": "table", "span": 7, "vis": PRIV, "key": "tkr",
                 "sort": ["_i", "asc"], "cols": COLS, "rows": shown, "fit": True, "grow": True, "focus": True,
                 "enter": "SEC {key}", "context": {"text": "ENTER → SEC · WATCH → ADD THE ROW TO THE WATCHLIST"}, "empty": "NONE OF ITS COMPANIES IN THE BROKER UNIVERSE"}]}


SCREEN = Screen(id="UNIV", title="Universe", fkey=None, status="live", public=False, tiers=("daily",),
                deps=DEPS, compute=compute, assemble=assemble, params=params, accept=accept, stamp=_stamp,
                uses_inputs=True,
                unknown_param="NOT A COUNTRY CODE (ISO-3, e.g. DEU)")
