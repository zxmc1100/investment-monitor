"""ODDS — what prediction markets price, read as data (Polymarket, Kalshi; never traded from here). Events by theme,
clean ones only (the rest under REJECTED with why), the cursor event's outcomes, the day's largest moves, the same
question priced on both venues, 24 h interest by theme, and what each source last answered. Private; typed, no key."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone

from monitor.odds import model, sources
from monitor.screens.base import Ctx, Screen
from monitor.screens.common import PRIV, kpi

DEPS = ("monitor.screens.odds", "monitor.screens.common", "monitor.screens.base", "monitor.odds.model",
        "monitor.odds.sources")
OUT_N = 15                  # outcomes kept a event (most likely first; a ladder's most traded first)
THEME_N = 60                # clean events listed a theme, most traded first (labelled "n OF m")
REJECTED_N = 120            # rejected events listed, most traded first (labelled)
MOVERS_N = 40
CROSS_N = 80
OUTCOMES_BYTES = 110_000    # the outcomes' share of the payload (< 300 KB): events past it say so
VENUE = {"PM": "POLYMARKET", "K": "KALSHI"}
FLAGS = ("STALE", "THIN", "WIDE", "NO BOOK", "DISPUTED", "RESOLVING", "ARB")
SOURCES = (("polymarket", "POLYMARKET"), ("kalshi_discovery", "KALSHI MARKETS LIST"), ("kalshi_prices", "KALSHI PRICES"))

EVENT_COLS = [{"k": "v", "label": "VENUE", "fmt": "badge", "vis": PRIV},
              {"k": "t", "label": "EVENT", "fmt": "text", "vis": PRIV},
              {"k": "o", "label": "LEADS", "fmt": "text", "vis": PRIV},
              {"k": "p", "label": "%", "fmt": "pct:1", "vis": PRIV, "align": "r"},
              {"k": "d1", "label": "1D PP", "fmt": "pp+:1", "vis": PRIV, "align": "r"},
              {"k": "vol", "label": "VOL 24H", "fmt": "int", "vis": PRIV, "align": "r"},
              {"k": "dep", "label": "DEPTH", "fmt": "int", "vis": PRIV, "align": "r", "lo": True},
              {"k": "end", "label": "ENDS", "fmt": "date", "vis": PRIV},
              {"k": "qc", "label": "QC", "fmt": "text", "vis": PRIV}]
OUT_COLS = [{"k": "o", "label": "OUTCOME", "fmt": "text", "vis": PRIV},
            {"k": "p", "label": "%", "fmt": "pct:1", "vis": PRIV, "align": "r"},
            {"k": "d1", "label": "1D PP", "fmt": "pp+:1", "vis": PRIV, "align": "r"},
            {"k": "vol", "label": "VOL 24H", "fmt": "int", "vis": PRIV, "align": "r"},
            {"k": "qc", "label": "QC", "fmt": "text", "vis": PRIV}]
MOVER_COLS = [{"k": "v", "label": "VENUE", "fmt": "badge", "vis": PRIV},
              {"k": "t", "label": "MARKET", "fmt": "text", "vis": PRIV},
              {"k": "p", "label": "%", "fmt": "pct:1", "vis": PRIV, "align": "r"},
              {"k": "d1", "label": "1D PP", "fmt": "pp+:1", "vis": PRIV, "align": "r"}]
CROSS_COLS = [{"k": "t", "label": "POLYMARKET ASKS", "fmt": "text", "vis": PRIV},
              {"k": "o", "label": "OUTCOME", "fmt": "text", "vis": PRIV},
              {"k": "pm", "label": "PM %", "fmt": "pct:1", "vis": PRIV, "align": "r"},
              {"k": "k", "label": "K %", "fmt": "pct:1", "vis": PRIV, "align": "r"},
              {"k": "gap", "label": "GAP PP", "fmt": "pp+:1", "vis": PRIV, "align": "r"},
              {"k": "kt", "label": "KALSHI ASKS", "fmt": "text", "vis": PRIV},
              {"k": "qc", "label": "QC", "fmt": "text", "vis": PRIV}]
SRC_COLS = [{"k": "src", "label": "SOURCE", "fmt": "text", "vis": PRIV},
            {"k": "at", "label": "ASKED UTC", "fmt": "text", "vis": PRIV},
            {"k": "n", "label": "MARKETS", "fmt": "int", "vis": PRIV, "align": "r"},
            {"k": "ok", "label": "CLEAN", "fmt": "int", "vis": PRIV, "align": "r"},
            *({"k": f.lower().replace(" ", "_"), "label": f, "fmt": "int", "vis": PRIV, "align": "r"} for f in FLAGS),
            {"k": "out", "label": "LEFT OUT", "fmt": "text", "vis": PRIV},
            {"k": "state", "label": "STATE", "fmt": "text", "vis": PRIV}]

HELP = [
    {"h": "WHAT IT IS", "vis": PRIV, "body": "What Polymarket and Kalshi price, read from their public market data (no "
     "key, no account — nothing is ever traded here). A price of 0.62 reads as a 62 % chance only if the market is "
     "live: every market is checked first (QC) and only clean events are listed by theme; the rest sit under REJECTED "
     "with the reason."},
    {"h": "QC", "vis": PRIV, "body": f"% = the bid/ask midpoint while the spread is at most {model.WIDE * 100:.0f} ¢, "
     f"else the last trade (Polymarket's own rule). WIDE: spread over {model.WIDE * 100:.0f} ¢. NO BOOK: no bid or no "
     f"ask. STALE: such a price's last trade is over a day old (a tight book needs no trade to be live). THIN: under {model.MIN_VOL:,} traded in 24 h and under {model.MIN_DEPTH:,} on the "
     "book (Polymarket, $) or held open (Kalshi, contracts). DISPUTED / RESOLVING: Polymarket's resolution is "
     f"challenged / proposed. ARB: outcomes that exclude each other whose bids sum past {100 + model.ARB_TOL * 100:.0f} "
     "% — the book contradicts itself. An event is clean when its lead (the favourite; for a ladder of dates or "
     "levels, its most traded market) is."},
    {"h": "SCOPE", "vis": PRIV, "body": "Left out and counted (SOURCES): sports and games, weather, entertainment, "
     "mention counts, and any market ending within a day (intraday bets). Polymarket: its 300 open events with the "
     f"most 24 h volume. Kalshi has no such order: once a day its open events are listed and the {sources.K_SERIES_N} "
     "most traded open series of each category (Kalshi's lifetime volume) are followed — the markets someone holds "
     f"or traded today; their prices every {sources.PRICES_MIN} min."},
    {"h": "UNITS", "vis": PRIV, "body": "VOL 24H: Polymarket = USDC traded, Kalshi = contracts ($1 each at payout) — "
     "different measures, never added. DEPTH: Polymarket = $ on the order book, Kalshi = open interest (contracts). "
     "1D PP: the day's move — Polymarket's own; Kalshi's on the price shown (mid to mid where both days had a tight "
     "book, else last trade to last trade). A source that fails is kept as last answered and asked again after "
     f"{sources.RETRY_MIN} min."},
    {"h": "BOTH VENUES", "vis": PRIV, "body": "The same question on both: titles sharing at least "
     f"{model.MATCH_MIN * 100:.0f} % of their words (years aside; years both name must meet); inside, outcomes of the "
     "same name (Hike 25bps = 25 bps increase) or, for dated ladders, the one market each has for the same deadline "
     f"(± {model.DEADLINE_DAYS} days). Both questions are shown: check the pairing. A gap beyond a few points between "
     "two clean markets is disagreement worth reading; with a flag it is mostly the flag."},
    {"h": "THEMES", "vis": PRIV, "body": "From Polymarket's tags (its own Geopolitics category first) and Kalshi's "
     "category sharpened by its series' tags (a tariff or a foreign leader = GEOPOLITICS, a company's numbers or its "
     "CEO = COMPANIES)."},
]


def _ago(iso: str | None) -> str:
    return (iso or "")[:16].replace("T", " ")


def _qc(fl) -> str:
    return " · ".join(fl) if fl else "OK"


def _pct(p):
    return None if p is None else round(p * 100, 1)


def compute(tier: str, ctx: Ctx) -> dict:
    if tier != "quote":
        raise ValueError(f"ODDS has no {tier!r} tier")
    g = sources.gather(force=ctx.force)
    now = datetime.now(timezone.utc)
    pr, pout = model.polymarket(g["pm"], now)
    kr, kout = model.kalshi(g["k_events"], g["k_series"], g["k_markets"], now)
    evs = model.events(pr + kr)
    clean = {e["key"] for e in evs if e["signal"]}
    sources.keep_day(pr + kr, clean, g["audit"], now)
    movers = sorted((r for r in pr + kr if r["ev"] in clean and not r["fl"] and r["d1"]), key=lambda r: -abs(r["d1"]))
    qc = {v: Counter(f for r in recs for f in (r["fl"] or ["OK"])) for v, recs in (("PM", pr), ("K", kr))}
    for e in evs:
        if "ARB" in e["fl"]:
            qc[e["v"]]["ARB"] += 1
    return {"events": [{**e, "n": len(e["markets"]), "sum": sum(m["p"] or 0 for m in e["markets"]),
                        "markets": e["markets"][:OUT_N]} for e in evs],
            "movers": movers[:MOVERS_N], "cross": model.cross(evs)[:CROSS_N],
            "n": {"PM": len(pr), "K": len(kr)}, "followed": g.get("k_followed"), "qc": qc, "out": {"PM": dict(pout), "K": dict(kout)},
            "audit": g["audit"], "asof": now.isoformat(timespec="seconds")}


def _row(e: dict, i: int) -> dict:
    lead = e["lead"]
    return {"_i": i, "k": e["key"], "v": e["v"], "t": e["title"], "o": lead["q"] if e["n"] > 1 or lead["q"] != e["title"]
            else "YES", "p": _pct(lead["p"]), "d1": lead["d1"], "vol": round(e["vol"]), "dep": round(e["oi"]),
            "end": lead["end"], "qc": _qc(e["fl"])}


def _listed(d: dict) -> dict[str, tuple[list[dict], int]]:
    """{view: (its events as listed, how many it has)} — clean events by theme, then REJECTED; most traded first."""
    groups = {th: [e for e in d["events"] if e["signal"] and e["th"] == th] for th in model.THEMES}
    out = {th: (evs[:THEME_N], len(evs)) for th, evs in groups.items() if evs}
    bad = [e for e in d["events"] if not e["signal"]]
    return {**out, "REJECTED": (bad[:REJECTED_N], len(bad))}


def _events(d: dict) -> dict:
    empty = "NO MARKET READ YET — the sources have not answered (SOURCES below)" if not d["events"] else None
    listed = _listed(d)
    views = {th: [_row(e, i) for i, e in enumerate(evs)] for th, (evs, _) in listed.items()}
    title = lambda th: f"{th} · {len(listed[th][0])} OF {listed[th][1]}" if listed[th][1] > len(listed[th][0]) else th
    tables = {th: {"id": "events", "n": 2, "title": title(th), "type": "table", "span": 8, "vis": PRIV, "key": "k",
                   "sort": ["_i", "asc"], "cols": EVENT_COLS, "rows": rows, "fit": True, "grow": True, "focus": True,
                   "empty": empty or ("NO MARKET FAILS QC" if th == "REJECTED" else "NONE"),
                   "context": {"text": "CLEAN EVENTS, MOST 24 H VOLUME FIRST · LEADS = THE FAVOURITE (A LADDER: ITS "
                               "MOST TRADED MARKET)" if th != "REJECTED" else "EVENTS WHOSE LEAD FAILS QC — "
                               "THEIR PRICE IS NOT A PROBABILITY", "vis": PRIV}}
              for th, rows in views.items()}
    return {"id": "events", "n": 2, "span": 8, "vis": PRIV, "picks": list(tables), "pick": next(iter(tables)),
            "views": tables}


def _outcomes(d: dict) -> dict:
    by, used = {}, 0
    listed = {e["key"] for evs, _ in _listed(d).values() for e in evs}
    for e in d["events"]:                   # most traded first: the budget goes to the busiest
        if e["key"] not in listed:
            continue
        rows = [{"_i": i, "o": m["q"], "p": _pct(m["p"]), "d1": m["d1"], "vol": None if m["vol"] is None else round(m["vol"]),
                 "qc": _qc(m["fl"])} for i, m in enumerate(e["markets"])]
        lead = e["lead"]
        ctx = " · ".join(x for x in (
            f"{e['n']} MARKET{'S' if e['n'] > 1 else ''}" + (f", {OUT_N} SHOWN" if e["n"] > OUT_N else ""),
            f"Σ {e['sum'] * 100:.1f} % (OUTCOMES EXCLUDE EACH OTHER)" if lead["x"] and e["n"] > 1 else
            ("A LADDER: EACH MARKET ITS OWN QUESTION" if e["n"] > 1 else ""),
            f"ENDS {lead['end']}" if lead["end"] else "", VENUE[e["v"]] + " " + e["url"].removeprefix("https://")) if x)
        blk = {"rows": rows, "context": ctx}
        cost = len(json.dumps(blk)) + len(e["key"]) + 4
        if used + cost > OUTCOMES_BYTES:
            break
        by[e["key"]] = blk
        used += cost
    return {"id": "outcomes", "n": 3, "title": "OUTCOMES", "type": "table", "span": 4, "vis": PRIV, "key": "o",
            "sort": ["_i", "asc"], "cols": OUT_COLS, "rows": [], "follows": "events", "rows_by_key": by, "fit": True,
            "context": {"text": "OUTCOMES NOT SENT FOR THIS EVENT (PAYLOAD LIMIT) — the event row carries its lead",
                        "vis": PRIV}}


def _movers(d: dict) -> dict:
    rows = [{"_i": i, "k": f"{r['v']}:{r['id']}", "v": r["v"],
             "t": r["et"] if r["q"] == r["et"] else f"{r['et']} · {r['q']}", "p": _pct(r["p"]), "d1": r["d1"]}
            for i, r in enumerate(d["movers"])]
    return {"id": "movers", "n": 4, "title": "1-DAY MOVERS", "type": "table", "span": 4, "vis": PRIV, "key": "k",
            "sort": ["_i", "asc"], "cols": MOVER_COLS, "rows": rows, "fit": True,
            "context": {"text": "CLEAN MARKETS OF CLEAN EVENTS, LARGEST MOVE IN 24 H", "vis": PRIV},
            "empty": "NO CLEAN MARKET MOVED"}


def _cross(d: dict) -> dict:
    rows = [{"_i": i, "k": f"{i}", "t": r["pm_t"], "o": r["o"] if r["o"] == r["k_o"] else f"{r['o']} = {r['k_o']}",
             "pm": _pct(r["pm"]), "k": _pct(r["k"]), "gap": r["gap"], "kt": r["k_t"], "qc": _qc(r["fl"])}
            for i, r in enumerate(d["cross"])]
    return {"id": "cross", "n": 5, "title": "BOTH VENUES", "type": "table", "span": 5, "vis": PRIV, "key": "k",
            "sort": ["_i", "asc"], "cols": CROSS_COLS, "rows": rows, "fit": True,
            "context": {"text": "THE SAME QUESTION ON POLYMARKET AND KALSHI, CLEAN PAIRS FIRST, LARGEST GAP FIRST — CHECK BOTH QUESTIONS",
                        "vis": PRIV}, "empty": "NO QUESTION FOUND ON BOTH"}


def _interest(d: dict) -> dict:
    vol: Counter = Counter()
    for e in d["events"]:
        vol[(e["th"], e["v"])] += e["vol"]
    unit = {"PM": "PM $", "K": "K CONTRACTS"}
    items = [{"label": f"{th} · {unit[v]}", "v": round(vol[(th, v)]), "fmt": "int", "vis": PRIV}
             for th in model.THEMES for v in ("PM", "K") if vol[(th, v)]]
    return {"id": "interest", "n": 6, "title": "24 H VOLUME BY THEME", "type": "bars", "span": 3, "vis": PRIV,
            "items": items, "context": {"text": "EVERY MARKET READ, CLEAN OR NOT · TWO UNITS, NEVER ADDED", "vis": PRIV}}


def _state(a: dict) -> str:
    if not a:
        return "NOT ASKED YET"
    if a.get("error") and (a.get("error_at") or "") >= (a.get("fetched") or ""):
        return (f"KEPT FROM {_ago(a['fetched'])} · " if a.get("fetched") else "NO ANSWER · ") + a["error"]
    return "OK"


def _kept(a: dict) -> str:
    """The daily archive's state (sources.keep_day): when it last kept the day, or why not."""
    if not a:
        return "NONE YET"
    return f"LAST KEPT {_ago(a['fetched'])} UTC" if _state(a) == "OK" else _state(a)


def _sources(d: dict) -> dict:
    rows = []
    for i, (sid, label) in enumerate(SOURCES):
        a = d["audit"].get(sid) or {}
        v = "PM" if sid == "polymarket" else "K"
        priced = sid != "kalshi_discovery"
        qc = d["qc"].get(v, {}) if priced else {}
        out = d["out"].get(v, {}) if priced else {}
        rows.append({"_i": i, "src": label, "at": _ago(a.get("fetched")), "n": d["n"].get(v) if priced else d["followed"],
                     "ok": qc.get("OK"), **{f.lower().replace(" ", "_"): qc.get(f) for f in FLAGS},
                     "out": ", ".join(f"{k} {n:,}" for k, n in sorted(out.items(), key=lambda kv: -kv[1])) or None,
                     "state": _state(a)})
    return {"id": "sources", "n": 7, "title": "SOURCES · QC", "type": "table", "span": 12, "vis": PRIV, "key": "src",
            "sort": ["_i", "asc"], "cols": SRC_COLS, "rows": rows,
            "context": {"text": "MARKETS READ (KALSHI'S LIST: THE MARKETS IT FOLLOWS), HOW MANY PASS QC AND WHY THE REST "
                                "DO NOT; WHAT WAS LEFT OUT OF SCOPE · DAILY ARCHIVE: " + _kept(d["audit"].get("archive") or {}),
                        "vis": PRIV}}


def assemble(parts: dict, meta: dict) -> dict:
    d = parts["quote"]
    evs = d["events"]
    clean = [e for e in evs if e["signal"]]
    gaps = [r for r in d["cross"] if not r["fl"]]
    return {"screen": "ODDS", "title": "Prediction markets", "meta": meta, "help": HELP,
            "context": {"text": f"POLYMARKET + KALSHI · {len(clean)} CLEAN EVENTS OF {len(evs)} · AS OF "
                                f"{_ago(d['asof'])} UTC · READ ONLY", "vis": PRIV},
            "panels": [
                {"id": "summary", "n": 1, "title": "SUMMARY", "type": "kpi", "span": 12, "vis": PRIV, "kcols": 6,
                 "items": [kpi("MARKETS READ", d["n"]["PM"] + d["n"]["K"], "int"),
                           kpi("CLEAN EVENTS", len(clean), "int"),
                           kpi("REJECTED EVENTS", len(evs) - len(clean), "int"),
                           kpi("PM VOL 24H $", sum(e["vol"] for e in evs if e["v"] == "PM"), "int"),
                           kpi("K VOL 24H CONTRACTS", sum(e["vol"] for e in evs if e["v"] == "K"), "int"),
                           kpi("WIDEST CLEAN GAP PP", max((abs(r["gap"]) for r in gaps), default=None), "num:1")]},
                _events(d), _outcomes(d), _movers(d), _cross(d), _interest(d), _sources(d)]}


SCREEN = Screen(id="ODDS", title="Prediction markets", fkey=None, status="live", public=False, tiers=("quote",),
                deps=DEPS, compute=compute, assemble=assemble)
