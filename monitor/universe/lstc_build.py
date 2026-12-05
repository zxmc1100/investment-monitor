"""`python -m monitor universe refresh [--max-asks N]` — the stock universe from Lang & Schwarz's stock list (the
venue Trade Republic routes its orders to; L&S lists a few more stocks than Trade Republic offers).

1. the list (monitor.data.lstc.stock_list): WKN, name, bid / ask of every stock, ~117 pages;
2. WKN → ISIN: data/universe/lstc_isins.json, seeded by universe_meta.csv's WKNs, the rest asked of L&S's search;
3. ISIN → Yahoo home ticker: tr_ticker_map.json, seeded by universe_meta.csv, the rest asked of Yahoo's search
   ("" = no hit, never asked again; an ISIN-named Stuttgart line from an older map is asked again);
4. data/universe/lstc_universe.csv (isin, wkn, name, country, lstc_id, spread_bps): the list monitor.universe.lookup
   reads. The name and country of a stock the old Trade Republic list knew stay its; a new one keeps L&S's name and
   its ISIN's country. spread_bps = ask − bid over the mid in one fixed mid-session quote file (yesterday's 14:00
   UTC, when Europe and the US both trade: a refresh in the evening ranks like one at noon), else the list's own
   bid / ask — MKT's liquidity.
The first run asks several thousand questions, a second apart (hours); the caches are saved every 100 asks, so an
interrupted run resumes. L&S refusing (HTTP 403 / 429 — it blocked a run of ~7,300 quick questions, 2026-12-05) ends
the questions for the run: the answers so far are kept, run it again later. A list under 90 % of the one before is refused: a broken page never shrinks the universe.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from urllib.error import HTTPError

import pandas as pd

from monitor import config
from monitor.data import lstc
from monitor.data.files import write_csv_atomic, write_text_atomic

COLS = ["isin", "wkn", "name", "country", "lstc_id", "spread_bps"]
FILE, ISINS, TICKERS = "lstc_universe.csv", "lstc_isins.json", "tr_ticker_map.json"
KEEP = 0.9                  # a new list must hold this share of the old one's rows
SPREAD_SLOT = "140000"      # 15:00 Frankfurt, 09:00 New York: both markets open
SAVE_EVERY = 100
USAGE = "usage: python -m monitor universe refresh [--max-asks N]"
# Yahoo's Stuttgart line named after the ISIN ("US0000000000.SG"): no fundamentals, no ticker anyone trades by
ISIN_NAMED = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]\.")


def pick_symbol(quotes: list[dict]) -> str | None:
    """The first search hit that is a real listing (not an ISIN-named line), upper-case; else None."""
    syms = (str(q.get("symbol") or "").upper() for q in quotes)
    return next((s for s in syms if s and not ISIN_NAMED.match(s)), None)


def yahoo_ticker(isin: str) -> str | None:
    """ISIN → its Yahoo ticker (the first real listing among the search hits). Network."""
    import yfinance as yf
    return pick_symbol(yf.Search(isin, max_results=5).quotes)


def _json(path: Path) -> dict:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _csv(path: Path) -> pd.DataFrame | None:
    try:
        return pd.read_csv(path, dtype=str).fillna("")
    except (OSError, ValueError):
        return None


def _save(root: Path, isins: dict, tickers: dict) -> None:
    write_text_atomic(root / ISINS, json.dumps(isins, sort_keys=True, indent=0))
    write_text_atomic(root / TICKERS, json.dumps(tickers, sort_keys=True, indent=0))


def _spread(bid, ask) -> float | None:
    return (ask - bid) / ((ask + bid) / 2) * 1e4 if bid and ask and ask >= bid else None


def refresh(root: Path | None = None, *, max_asks: int | None = None, pace: float | None = None,
            _list=None, _isin=None, _search=None, _quotes=None, log=lambda s: None) -> dict:
    """Build lstc_universe.csv under `root` (default config.UNIVERSE_DIR). {rows, new_isins, new_tickers, asks,
    written, reason}. Network through _list / _isin / _search (defaults: L&S's list, L&S's search, Yahoo's)."""
    root = Path(root or config.UNIVERSE_DIR)
    out = {"rows": 0, "new_isins": 0, "new_tickers": 0, "asks": 0, "written": False, "reason": ""}
    try:
        listing = (_list or lstc.stock_list)()
    except Exception as e:                            # unreachable, cut off, a page that is no list
        return {**out, "reason": f"L&S's list unreachable ({type(e).__name__}): the list was not replaced"}
    _isin, _search = _isin or lstc.isin_of, _search or yahoo_ticker
    meta, tr = _csv(root / "universe_meta.csv"), _csv(root / "tr_universe.csv")
    seed_isin = ({w.upper(): i for w, i in zip(meta["local_id"], meta["isin"]) if w and i}
                 if meta is not None and "local_id" in meta else {})
    live = meta[meta["exit_reason"] == ""] if meta is not None and "exit_reason" in meta else meta
    seed_tick = {i: t for i, t in zip(live["isin"], live["ticker"]) if i and t} if live is not None else {}
    names = {**({i: n for i, n in zip(meta["isin"], meta["name"]) if i and n} if meta is not None else {}),
             **({i: n for i, n in zip(tr["isin"], tr["name"]) if i and n} if tr is not None else {})}
    countries = {i: c for i, c in zip(tr["isin"], tr["country"]) if i and c} if tr is not None else {}
    isins, tickers = _json(root / ISINS), _json(root / TICKERS)

    refused: list[int] = []

    def ask(fn, arg):
        if refused or (max_asks is not None and out["asks"] >= max_asks):
            return False, None
        out["asks"] += 1
        if out["asks"] % SAVE_EVERY == 0:
            _save(root, isins, tickers)
            log(f"{out['asks']} asks · {out['new_isins']} ISINs · {out['new_tickers']} tickers")
        time.sleep(1.0 if pace is None else pace)
        try:
            return True, fn(arg)
        except HTTPError as e:
            if e.code in (403, 429):                  # refused: no further question this run
                refused.append(e.code)
                log(f"refused (HTTP {e.code}) after {out['asks']} asks — stopping the questions")
            return False, None
        except Exception:                             # unreachable / throttled: asked again next run
            return False, None

    def isin_of(wkn: str) -> str:
        if wkn in isins:
            return isins[wkn]
        if wkn in seed_isin:
            return seed_isin[wkn]
        ok, got = ask(_isin, wkn)
        if ok:
            isins[wkn] = got or ""
            out["new_isins"] += bool(got)
        return got or ""

    found = [(r, isin_of(str(r["wkn"]).upper())) for r in listing]
    for _, i in found:
        if i and (i not in tickers or ISIN_NAMED.match(tickers[i] or "")):
            if i in seed_tick and not ISIN_NAMED.match(seed_tick[i]):
                tickers[i] = seed_tick[i]
                continue
            ok, got = ask(_search, i)
            if ok:
                tickers[i] = got or ""
                out["new_tickers"] += bool(got)
    _save(root, isins, tickers)
    quotes = (_quotes or (lambda: lstc.quotes("yesterday", SPREAD_SLOT) or lstc.quotes("", SPREAD_SLOT)))()
    rows, seen = [], set()
    for r, i in found:
        if i and i not in seen:
            seen.add(i)
            rows.append({"isin": i, "wkn": str(r["wkn"]).upper(), "name": names.get(i) or r["name"],
                         "country": countries.get(i) or i[:2], "lstc_id": r["lstc_id"],
                         "spread_bps": _spread(*quotes[i]) if i in quotes else _spread(r.get("bid"), r.get("ask"))})
    out["rows"] = len(rows)
    old = _csv(root / FILE)
    unasked = sum(1 for r in listing if str(r["wkn"]).upper() not in isins and str(r["wkn"]).upper() not in seed_isin)
    if not rows:
        out["reason"] = "L&S answered no stocks: the list was not replaced"
    elif unasked > (1 - KEEP) * len(listing):
        why = f"L&S refused (HTTP {refused[0]})" if refused else "capped or throttled"
        out["reason"] = (f"{unasked} of {len(listing)} stocks still without an answer ({why}): the list was not "
                         "replaced — run it again" + (" later (hours)" if refused else "") + ", it resumes")
    elif old is not None and len(rows) < KEEP * len(old):
        out["reason"] = f"{len(rows)} stocks, under 90 % of the {len(old)} before: the list was not replaced"
    else:
        write_csv_atomic(pd.DataFrame(rows, columns=COLS), root / FILE, index=False)
        out["written"] = True
    return out


def main(argv) -> int:
    argv = list(argv)
    if not (argv[:1] == ["refresh"] and (len(argv) == 1 or (len(argv) == 3 and argv[1] == "--max-asks"
                                                             and argv[2].isdigit()))):
        print(USAGE, file=sys.stderr)
        return 2
    got = refresh(max_asks=int(argv[2]) if len(argv) == 3 else None, log=lambda s: print(s, flush=True))
    print(f"{got['rows']} stocks · {got['new_isins']} new ISINs · {got['new_tickers']} new tickers · "
          f"{got['asks']} asks" + ("" if got["written"] else f" — {got['reason']}"), flush=True)
    return 0 if got["written"] else 1
