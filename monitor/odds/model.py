"""Prediction markets read as data (pure): Polymarket's and Kalshi's answers become one market record each, QC-flagged,
then grouped into events with a lead market. A flagged price is shown as what it is, never as a probability.

Record: v (PM | K), ev (event key), et (event title), id, q (outcome or question), p (price 0–1: the bid/ask mid while
the spread is tight, else the last trade), bid, ask, d1 (1-day change, pp), vol (24 h volume: USDC traded on
Polymarket, contracts of $1 face on Kalshi — never added together), oi (Polymarket: $ on the book; Kalshi: open
interest, contracts), end (YYYY-MM-DD), th (theme), x (the event's outcomes exclude each other), fl (QC flags), url.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone

WIDE = 0.10              # spread over which a mid means nothing (Polymarket's own page then shows the last trade)
MIN_VOL = 1_000          # 24 h volume under which a market is THIN …
MIN_DEPTH = 10_000       # … unless this much sits on its book (PM, $) or is held open (K, contracts)
ARB_TOL = 0.02           # an exclusive book whose bids sum past 1 + this pays more than the one winner can: ARB
HORIZON = timedelta(days=1)   # a market ending sooner is an intraday bet (daily prices, temperatures), not a view
THEMES = ("GEOPOLITICS", "MACRO", "COMPANIES", "POLITICS", "CRYPTO", "OTHER")
ENDS_SOON = "ENDS WITHIN A DAY"

# Left out by Polymarket tag (lower case) — counted under the reason, never read
PM_OUT = {"SPORTS · GAMES": {"sports", "sport", "esports", "games", "nfl", "nba", "soccer", "chess", "tennis", "golf",
                             "ufc", "football", "basketball", "baseball", "hockey", "mlb", "nhl", "ncaa", "cfb",
                             "ncaaf", "f1", "formula 1", "boxing", "cricket", "olympics"},
          "WEATHER": {"weather", "daily temperature", "highest temperature", "climate & weather"},
          "ENTERTAINMENT": {"movies", "box office", "awards", "celebrities", "music", "pop culture", "tv", "youtube"},
          "MENTIONS": {"tweet markets", "mentions"}}
K_OUT = {"Sports": "SPORTS · GAMES", "Entertainment": "ENTERTAINMENT", "Social": "ENTERTAINMENT",
         "Climate and Weather": "WEATHER", "Mentions": "MENTIONS"}
# Polymarket tags → theme, tried in this order: its own Geopolitics category first (its tags are loose: a ceasefire
# market carries "Israel Election"), a Fed market tagged Politics is MACRO, a vote is POLITICS wherever it is
PM_THEMES = (
    ("CRYPTO", {"crypto", "bitcoin", "ethereum", "solana", "xrp", "crypto prices", "stablecoins"}),
    ("GEOPOLITICS", {"geopolitics"}),
    ("MACRO", {"economy", "fed", "fed rates", "fomc", "economic policy", "macro indicators", "cpi release", "inflation",
               "global rates", "recession", "gdp", "jobs", "unemployment", "interest rates", "oil", "commodities",
               "gold", "treasuries", "indices", "s&p 500"}),
    ("COMPANIES", {"business", "big tech", "earnings", "ipos", "ipo", "tech", "ai", "openai", "anthropic", "nvidia",
                   "tesla", "apple", "microsoft", "google", "meta", "amazon", "spacex", "stocks", "pre-market",
                   "company news", "ceos", "m&a"}),
    ("POLITICS", {"elections", "global elections", "world elections", "us election", "main election", "2028 election",
                  "2028 presidential election", "primaries", "midterms", "french election", "french elections",
                  "israel election", "post election", "international election props"}),
    ("GEOPOLITICS", {"geopolitics", "world", "middle east", "ukraine", "russia", "iran", "israel", "china", "taiwan",
                     "gaza", "nato", "military actions", "military strikes", "multi strikes", "foreign policy",
                     "peace deal", "ukraine peace deal", "iran ceasefire", "israel x iran", "u.s. x iran",
                     "strait of hormuz", "shipping", "yemen", "venezuela", "north korea", "tariffs", "trade war",
                     "sanctions", "putin", "zelensky", "zelenskyy", "khamenei", "iran regime", "xi", "india",
                     "pakistan", "europe"}),
    ("POLITICS", {"politics", "trump", "congress", "senate", "us politics", "trump cabinet", "cabinet shakeup",
                  "scotus", "courts", "government shutdown"}),
)
K_CATEGORY = {"Crypto": "CRYPTO", "Economics": "MACRO", "Financials": "MACRO", "Commodities": "MACRO",
              "Companies": "COMPANIES", "Business": "COMPANIES", "Elections": "POLITICS", "Politics": "POLITICS",
              "World": "GEOPOLITICS"}
K_GEO_TAGS = {"International", "Israel & Middle East", "Europe & EU", "Asia & Pacific", "Latin America",
              "World leaders", "Shipping lanes", "Iran", "Trade & tariffs", "Russia", "Ukraine", "China",
              "Global institutions"}
K_COMPANY_TAGS = {"Companies", "Company news", "Company metrics", "Earnings & KPIs", "KPI metrics", "Earnings", "CEOs",
                  "IPOs", "Product launches", "Tech", "AI"}


def pm_out(tags) -> str | None:
    """Why an event with these tags is left out (None: it is read)."""
    low = {t.lower() for t in tags}
    return next((k for k, names in PM_OUT.items() if low & names), None)


def pm_theme(tags) -> str:
    low = {t.lower() for t in tags}
    return next((th for th, names in PM_THEMES if low & names), "OTHER")


def k_theme(category: str | None, tags) -> str:
    """Kalshi's category, sharpened by its series' tags: a tariff or a foreign leader is GEOPOLITICS, a company's
    numbers or its CEO COMPANIES, whatever category Kalshi files it under (a vote stays POLITICS, a coin CRYPTO)."""
    tags = set(tags or ())
    if category in ("Crypto", "Elections"):
        return K_CATEGORY[category]
    if tags & K_GEO_TAGS:
        return "GEOPOLITICS"
    return "COMPANIES" if tags & K_COMPANY_TAGS else K_CATEGORY.get(category or "", "OTHER")


def _f(x) -> float | None:
    """A number from an answer: None for anything else ("n/a", "nan", "inf")."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _when(s) -> datetime | None:
    """A time from an answer, UTC when it names no offset; None for anything else."""
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _soon(end: datetime | None, now: datetime) -> bool:
    return end is not None and end - now < HORIZON


def _qc(bid, ask, last, vol, depth) -> tuple[float | None, list[str]]:
    """(the price shown, its flags). A tight two-sided book is a live price even on a day without a trade."""
    book = bid is not None and ask is not None and 0 < bid <= ask < 1
    last = last if last and last > 0 else None            # 0 = never traded
    if book and ask - bid <= WIDE:
        p, fl = round((bid + ask) / 2, 4), []
    else:
        p, fl = last, ["WIDE" if book else "NO BOOK"]
    if fl and not vol:                      # the price is a last trade, and that trade is over a day old
        fl.append("STALE")
    elif (vol or 0) < MIN_VOL and (depth or 0) < MIN_DEPTH:
        fl.append("THIN")
    return p, fl


def polymarket(events: list[dict], now: datetime) -> tuple[list[dict], Counter]:
    """Gamma /events → (records, markets left out by reason)."""
    recs, out = [], Counter()
    for e in events:
        tags = [t.get("label") or "" for t in e.get("tags") or []]
        why = pm_out(tags)
        x = bool(e.get("negRisk") or e.get("enableNegRisk"))
        for m in e.get("markets") or []:
            if m.get("closed") or not m.get("active", True):
                continue
            end = _when(m.get("endDate") or e.get("endDate"))
            if why or _soon(end, now):
                out[why or ENDS_SOON] += 1
                continue
            bid, ask, last, vol = (_f(m.get(k)) for k in ("bestBid", "bestAsk", "lastTradePrice", "volume24hr"))
            p, fl = _qc(bid, ask, last, vol, _f(m.get("liquidityNum")))
            fl += {"disputed": ["DISPUTED"], "proposed": ["RESOLVING"]}.get(m.get("umaResolutionStatus") or "", [])
            sides = m.get("outcomes") or "[]"
            try:
                sides = sides if isinstance(sides, list) else json.loads(sides)
            except (TypeError, ValueError):     # a malformed answer: read as a plain question
                sides = []
            q = m.get("groupItemTitle") or m.get("question") or ""
            if isinstance(sides, list) and sides and [str(s).lower() for s in sides] != ["yes", "no"]:
                q = f"{q} → {str(sides[0]).upper()}"
            d1 = _f(m.get("oneDayPriceChange"))
            recs.append({"v": "PM", "ev": f"PM:{e.get('id')}", "et": e.get("title") or "", "id": str(m.get("id")),
                         "q": q, "p": p, "bid": bid, "ask": ask, "d1": None if d1 is None else round(d1 * 100, 1),
                         "vol": vol, "oi": _f(m.get("liquidityNum")), "end": end and end.date().isoformat(),
                         "th": pm_theme(tags), "x": x, "fl": fl, "url": f"https://polymarket.com/event/{e.get('slug')}"})
    return recs, out


def kalshi(events: dict, series: dict, markets: list[dict], now: datetime) -> tuple[list[dict], Counter]:
    """/markets answers, with their events' (/events: title, series, category, mutually_exclusive) and series'
    (/series: tags) → (records, markets left out by reason)."""
    recs, out = [], Counter()
    for m in markets:
        e = events.get(m.get("event_ticker")) or {}
        why = K_OUT.get(e.get("category") or "")
        end = _when(m.get("close_time"))
        if why or _soon(end, now):
            out[why or ENDS_SOON] += 1
            continue
        bid, ask, last, prev, pbid, pask, vol, oi = (_f(m.get(k)) for k in (
            "yes_bid_dollars", "yes_ask_dollars", "last_price_dollars", "previous_price_dollars",
            "previous_yes_bid_dollars", "previous_yes_ask_dollars", "volume_24h_fp", "open_interest_fp"))
        p, fl = _qc(bid, ask, last, vol, oi)
        then, _ = _qc(pbid, pask, None, 1, MIN_DEPTH)       # the mid a day ago, None unless its book was tight
        # the day's move on the price shown: mid to mid where both days have one, else last trade to last trade
        mid = not {"WIDE", "NO BOOK"} & set(fl)
        d1 = p - then if mid and p is not None and then is not None else last - prev if last and prev else None
        st = e.get("series_ticker") or ""
        recs.append({"v": "K", "ev": f"K:{m.get('event_ticker')}", "et": e.get("title") or m.get("title") or "",
                     "id": m.get("ticker"), "q": m.get("yes_sub_title") or m.get("title") or "", "p": p, "bid": bid,
                     "ask": ask, "d1": None if d1 is None else round(d1 * 100, 1), "vol": vol, "oi": oi,
                     "end": end and end.date().isoformat(),
                     "th": k_theme(e.get("category"), (series.get(st) or {}).get("tags")),
                     "x": bool(e.get("mutually_exclusive")), "fl": fl, "url": f"https://kalshi.com/markets/{st.lower()}"})
    return recs, out


def events(records: list[dict]) -> list[dict]:
    """Markets grouped by event, most 24 h volume first. Lead = the favourite where outcomes exclude each other, else
    the most traded market (a ladder of dates or levels). SIGNAL = the lead is clean and the book coherent."""
    by: dict[str, list[dict]] = {}
    for r in records:
        by.setdefault(r["ev"], []).append(r)
    out = []
    for key, ms in by.items():
        x = ms[0]["x"]
        ms = sorted(ms, key=lambda m: -((m["p"] if x else m["vol"]) or 0))
        lead = ms[0]
        fl = list(lead["fl"])
        if x and len(ms) > 1 and sum(m["bid"] or 0 for m in ms) > 1 + ARB_TOL:
            fl.append("ARB")
        out.append({"key": key, "v": lead["v"], "title": lead["et"], "th": lead["th"], "lead": lead, "markets": ms,
                    "vol": sum(m["vol"] or 0 for m in ms), "oi": sum(m["oi"] or 0 for m in ms), "fl": fl,
                    "signal": not fl, "url": lead["url"]})
    return sorted(out, key=lambda e: -e["vol"])



MATCH_MIN = 0.7          # share of title words two venues' questions must have in common (years aside) to be paired
DEADLINE_DAYS = 3        # two markets of dated ladders are the same question when their deadlines are this close
_STOP = {"the", "a", "an", "of", "in", "on", "by", "to", "for", "will", "be", "is", "who", "what", "which", "next",
         "before", "after", "end", "at", "and", "or", "than", "this", "year", "get"}
_LABEL_STOP = _STOP | {"fed", "rate", "rates"}            # "Fed maintains rate" is the outcome "No change"
_SYN = {"hike": "increase", "hikes": "increase", "raise": "increase", "cut": "decrease", "cuts": "decrease",
        "maintains": "hold", "maintain": "hold", "unchanged": "hold", "pause": "hold"}
_MONTHS = {m[:3]: m for m in ("january", "february", "march", "april", "may", "june", "july", "august", "september",
                              "october", "november", "december")}
_YEAR = r"(?:19|20)\d\d"


def _plain(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    t = t.replace("u.s.", "us").replace("no change", "hold")
    return re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", t)          # 25bps → 25 bps


def words(text: str, label: bool = False) -> frozenset[str]:
    """The words that carry a title's (or an outcome's) meaning: lower case, accents and punctuation off, one word a
    synonym (hike = increase), years and fillers dropped."""
    stop = _LABEL_STOP if label else _STOP
    # numbers keep their decimals ("2.5" is not "5.2"); an outcome keeps its bounds ("Hike >25bps" is not "Hike 25bps")
    ws = (_SYN.get(w, _MONTHS.get(w, w)) for w in re.findall(
        r"[<>]?\d+(?:[.,]\d+)*\+?|[a-z]+" if label else r"\d+(?:[.,]\d+)*|[a-z]+", _plain(text)))
    return frozenset(w for w in ws if w not in stop and not re.fullmatch(_YEAR, w))


def years(text: str) -> set[int]:
    """The years a title names; "before 2027" (also "before Jan 1, 2027") names 2026."""
    t = _plain(text)
    before = {int(y) - 1 for y in re.findall(rf"before (?:jan(?:uary)? 1,? )?({_YEAR})", t)}
    return before | {int(y) for y in re.findall(_YEAR, re.sub(rf"before (?:jan(?:uary)? 1,? )?{_YEAR}", "", t))}


def _days(a: str | None, b: str | None) -> float:
    try:
        return abs((datetime.fromisoformat(a) - datetime.fromisoformat(b)).days)
    except (TypeError, ValueError):
        return float("inf")


def _pairs(a: dict, b: dict) -> list[tuple[dict, dict]]:
    """Markets of two paired events that ask the same: outcomes of the same name where the outcomes exclude each other
    (candidates, Fed moves; a name either side gives twice pairs nothing); else the one market each side has for the same deadline (dated ladders)."""
    if a["markets"][0]["x"] and b["markets"][0]["x"]:
        named = lambda ms: Counter(words(m["q"], True) for m in ms)
        once = {w for w, n in named(a["markets"]).items() if n == 1} & {w for w, n in named(b["markets"]).items() if n == 1}
        by = {words(m["q"], True): m for m in b["markets"]}
        return [(m, by[w]) for m in a["markets"] if (w := words(m["q"], True)) and w in once]
    out = []
    for m in a["markets"]:
        near = [n for n in b["markets"] if _days(m["end"], n["end"]) <= DEADLINE_DAYS]
        if len(near) == 1 and [x for x in a["markets"] if _days(x["end"], near[0]["end"]) <= DEADLINE_DAYS] == [m]:
            out.append((m, near[0]))
    return out


def cross(evs: list[dict]) -> list[dict]:
    """The same question on both venues. Events pair one to one, best first, when their title words overlap by
    MATCH_MIN, name the same other numbers (a strike is the question) and the years their titles name (if both name
    any) meet; inside a pair, markets pair by _pairs. Both
    titles and both outcomes are kept: the reader checks every pairing. Clean pairs first (a flagged side's gap is
    mostly its flag), largest gap first."""
    pm = [e for e in evs if e["v"] == "PM"]
    ks = [e for e in evs if e["v"] == "K"]
    kw = [words(e["title"]) for e in ks]
    ky = [years(e["title"]) for e in ks]
    index: dict[str, set[int]] = {}
    for i, ws in enumerate(kw):
        for w in ws:
            index.setdefault(w, set()).add(i)
    cand = []
    num = lambda ws: {w for w in ws if w[0].isdigit()}
    for j, e in enumerate(pm):
        ws, ys = words(e["title"]), years(e["title"])
        for i in set().union(*(index.get(w, set()) for w in ws)) if ws else ():
            score = len(ws & kw[i]) / len(ws | kw[i])
            if score >= MATCH_MIN and num(ws) == num(kw[i]) and not (ys and ky[i] and not ys & ky[i]):
                cand.append((score, j, i))
    rows, used_pm, used_k = [], set(), set()
    for score, j, i in sorted(cand, key=lambda c: -c[0]):
        if j in used_pm or i in used_k:
            continue
        a, b = pm[j], ks[i]
        pairs = _pairs(a, b)
        if not pairs:                         # same words, no common market: both stay free for a better partner
            continue
        used_pm.add(j)
        used_k.add(i)
        for m, n in pairs:
            if m["p"] is None or n["p"] is None:
                continue
            rows.append({"o": m["q"], "k_o": n["q"], "pm": m["p"], "k": n["p"], "gap": round((m["p"] - n["p"]) * 100, 1),
                         "pm_t": a["title"], "k_t": b["title"], "th": a["th"], "score": round(score, 2),
                         "fl": [f"PM {f}" for f in m["fl"]] + [f"K {f}" for f in n["fl"]]})
    return sorted(rows, key=lambda r: (bool(r["fl"]), -abs(r["gap"])))
