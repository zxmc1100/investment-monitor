"""Polymarket and Kalshi, read: their public market-data APIs (no key, no account), asked by a plain client that says
what it is. `_get` is the one network call (tests replace it). Every answer is kept in ODDS_DIR with when it came;
a failed or refused ask keeps the last good answer and records the error (`audit`), so the screen never blanks.

Polymarket's Gamma API sorts events by 24 h volume itself: the top PM_PAGES pages are read (sports excluded there).
Kalshi's has no such order and ~18,000 open events, so its markets are FOLLOWED: once a day `kalshi_discover` lists
the open events (their category), ranks each read category's open series by Kalshi's lifetime volume and keeps the
markets of the K_SERIES_N most traded that someone holds or traded today; every PRICES_MIN `kalshi_prices` asks for those markets by ticker.
"""
from __future__ import annotations

import gzip
import json
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from monitor import config
from monitor.data.files import write_bytes_durable, write_text_atomic
from monitor.odds.model import _f, _when

ODDS_DIR = config.LOCAL_DIR / "odds"
UA = "investment-monitor/1.0 (local research tool)"
GAMMA = "https://gamma-api.polymarket.com"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
PRICES_MIN = 10                 # a market's price is asked again after this long (the screen's quote tier pokes it)
DISCOVER_H = 24                 # Kalshi's followed markets are listed again after this long
PM_PAGE, PM_PAGES = 100, 3      # Polymarket events a page (it serves > 50 gzip only), pages read: the 300 most traded
K_SERIES_N = 30                 # Kalshi: open series followed per category, most lifetime volume first
K_BATCH = 150                   # tickers an ask (~300 makes the URL too long: HTTP 414)
RETRY_MIN = 15                  # a source that failed is not asked again for this long (unless forced)
MAX_PAGES = 400                 # a Kalshi list read no further (open events: ~90 pages of 200)
K_PACE_S = 0.05                 # between Kalshi asks (its public limit: 20 a second; an ask takes ~0.3 s)
K_INTRADAY = {"fifteen_min", "hourly", "daily"}     # series that settle within a day: bets on noise, never followed
K_OUT = {"Sports", "Entertainment", "Social", "Climate and Weather", "Mentions"}  # = model.K_OUT, never asked
PM_EVENT = ("id", "title", "slug", "negRisk", "enableNegRisk", "endDate")
PM_MARKET = ("id", "question", "outcomes", "bestBid", "bestAsk", "lastTradePrice", "volume24hr", "liquidityNum",
             "oneDayPriceChange", "endDate", "groupItemTitle", "umaResolutionStatus", "active", "closed")
K_MARKET = ("ticker", "event_ticker", "yes_bid_dollars", "yes_ask_dollars", "last_price_dollars",
            "previous_price_dollars", "previous_yes_bid_dollars", "previous_yes_ask_dollars", "volume_24h_fp", "open_interest_fp", "close_time", "title", "yes_sub_title",
            "status")


def real_get(url: str, timeout: float = 60) -> bytes:
    """GET, raise OSError on anything but 200 (urllib's HTTPError and URLError are OSErrors); gzip answers unpacked."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise OSError(f"HTTP {r.status} from {url.split('?')[0]}")
        body = r.read()
        return gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body


_get = real_get


def _json(url: str):
    return json.loads(_get(url))


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def audit() -> dict:
    """{source: {fetched, n, error?, error_at?}} — what each ask last brought."""
    try:
        return json.loads((ODDS_DIR / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _read(p) -> object | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):           # none yet, or a broken file: nothing kept
        return None


def kept(name: str, ttl_s: float, ask, *, force: bool = False, now: float | None = None):
    """The kept answer while younger than ttl_s, else ask() again — but not within RETRY_MIN of a failed ask (a 429
    must not bring a crawl a minute). A failed or empty ask keeps the kept answer (None when there never was one)
    and records the error."""
    p = ODDS_DIR / f"{name}.json"
    now = time.time() if now is None else now
    rec = audit().get(name, {})
    if not force and ((p.exists() and 0 <= now - p.stat().st_mtime < ttl_s)
                      or 0 <= now - rec.get("error_s", -1e18) < RETRY_MIN * 60):
        return _read(p)
    try:
        data = ask()
        if not data:
            raise OSError("empty answer")
        write_text_atomic(p, json.dumps(data))
        rec = {"fetched": _iso(now), "n": len(data)}
    except Exception as e:                  # noqa: BLE001 — any failure keeps the last good answer
        rec = {**rec, "error": f"{type(e).__name__}: {e}"[:200], "error_at": _iso(now), "error_s": now}
        data = _read(p)
    _record(name, rec)
    return data


def _record(name: str, rec: dict) -> None:
    m = audit()
    m[name] = rec
    write_text_atomic(ODDS_DIR / "meta.json", json.dumps(m, indent=1, sort_keys=True))


def keep_day(records: list[dict], clean: set, asked: dict, now: datetime) -> Path | None:
    """Every market read (price, QC flags, whether its event was clean) into ODDS_DIR/archive/<UTC day>.jsonl.gz: the
    day's LAST snapshot, rewritten once prices can be PRICES_MIN newer — a history of what the venues said and how far to
    trust it, which cannot be asked for later. Line 1 = {at, fetched per source}. Nothing to keep or a failed write leaves
    the day's file as it was; either way the outcome is recorded under "archive" in the audit."""
    if not records:
        return None
    s = now.timestamp()
    p = ODDS_DIR / "archive" / f"{now.astimezone(timezone.utc):%Y-%m-%d}.jsonl.gz"
    rec = audit().get("archive", {})
    if p.exists() and 0 <= s - rec.get("s", -1e18) < PRICES_MIN * 60:
        return None
    lines = [{"at": _iso(s), "fetched": {k: v["fetched"] for k, v in asked.items() if v.get("fetched")}}]
    lines += [{**{k: v for k, v in r.items() if k != "url"}, "clean": r["ev"] in clean} for r in records]
    try:
        write_bytes_durable(p, gzip.compress("\n".join(json.dumps(x, separators=(",", ":")) for x in lines).encode("utf-8"), mtime=0))
    except OSError as e:
        _record("archive", {**rec, "error": f"{type(e).__name__}: {e}"[:200], "error_at": _iso(s)})
        return None
    _record("archive", {"fetched": _iso(s), "n": len(records), "s": s})
    return p


def _trim(d: dict, keys) -> dict:
    return {k: d[k] for k in keys if k in d}


def polymarket() -> list[dict]:
    """The PM_PAGES × PM_PAGE open events with the most 24 h volume (sports, tag 1, left out by Polymarket itself)."""
    out = []
    for page in range(PM_PAGES):
        q = urlencode({"active": "true", "closed": "false", "order": "volume24hr", "ascending": "false",
                       "exclude_tag_id": 1, "limit": PM_PAGE, "offset": page * PM_PAGE})
        evs = _json(f"{GAMMA}/events?{q}")
        out += [{**_trim(e, PM_EVENT), "tags": [{"label": t.get("label")} for t in e.get("tags") or []],
                 "markets": [_trim(m, PM_MARKET) for m in e.get("markets") or []]} for e in evs]
        if len(evs) < PM_PAGE:
            break
    return out


def _pages(path: str, params: dict, key: str) -> list[dict]:
    """Every page of a Kalshi list (cursor-paged), paced."""
    out, cursor = [], ""
    for _ in range(MAX_PAGES):
        q = urlencode({**params, **({"cursor": cursor} if cursor else {})})
        j = _json(f"{KALSHI}{path}?{q}")
        out += j.get(key) or []
        cursor = j.get("cursor") or ""
        time.sleep(K_PACE_S)
        if not cursor or not j.get(key):
            break
    return out


def _ends_soon(close: str | None, now: datetime) -> bool:
    t = _when(close)
    return t is not None and t - now < timedelta(days=1)


def _held_or_traded(m: dict) -> bool:
    """A strike nobody holds and nobody traded today (most of a ladder's) can carry no signal: not followed."""
    return any((_f(m.get(k)) or 0) > 0 for k in ("open_interest_fp", "volume_24h_fp"))


def kalshi_discover(now: datetime | None = None) -> dict:
    """{events: {event_ticker: {title, series_ticker, category, mutually_exclusive}}, series: {ticker: {tags, category,
    volume, frequency}}, tickers: [the followed markets], markets: [their answers now]}."""
    now = now or datetime.now(timezone.utc)
    events = {e["event_ticker"]: _trim(e, ("title", "series_ticker", "category", "mutually_exclusive"))
              for e in _pages("/events", {"status": "open", "limit": 200}, "events")
              if e.get("category") and e["category"] not in K_OUT}
    open_series = {e["series_ticker"] for e in events.values()}
    series, follow = {}, []
    for cat in sorted({e["category"] for e in events.values()}):
        got = _json(f"{KALSHI}/series?category={quote(cat)}&include_volume=true").get("series") or []
        time.sleep(K_PACE_S)
        mine = [s for s in got if s.get("ticker") in open_series and s.get("frequency") not in K_INTRADAY]
        for s in mine:
            series.setdefault(s["ticker"], {"tags": s.get("tags") or [], "category": s.get("category"),
                                            "volume": _f(s.get("volume_fp")) or 0, "frequency": s.get("frequency")})
        follow += [s["ticker"] for s in sorted(mine, key=lambda s: -(_f(s.get("volume_fp")) or 0))[:K_SERIES_N]
                   if s["ticker"] not in follow]           # a series Kalshi lists under two categories: once
    markets = []
    for st in follow:
        markets += [_trim(m, K_MARKET) for m in _pages("/markets", {"series_ticker": st, "status": "open",
                                                                   "limit": 1000}, "markets")
                    if not _ends_soon(m.get("close_time"), now) and _held_or_traded(m)]
    if not markets:
        raise OSError("no open market followed")          # an empty list never replaces the day's last good one
    return {"events": events, "series": series, "tickers": [m["ticker"] for m in markets], "markets": markets}


def kalshi_prices(tickers: list[str]) -> list[dict]:
    """The followed markets' answers now, K_BATCH tickers an ask."""
    out = []
    for i in range(0, len(tickers), K_BATCH):
        out += [_trim(m, K_MARKET) for m in
                _json(f"{KALSHI}/markets?limit=1000&tickers={','.join(tickers[i:i + K_BATCH])}").get("markets") or []]
        time.sleep(K_PACE_S)
    return out


def gather(force: bool = False) -> dict:
    """What the screen reads: Polymarket's events, Kalshi's followed markets (prices no older than PRICES_MIN; the
    discovery's own answers until a price ask has come), and the audit."""
    pm = kept("polymarket", PRICES_MIN * 60, polymarket, force=force) or []
    disc = kept("kalshi_discovery", DISCOVER_H * 3600, kalshi_discover, force=force) or {}
    f, k = ODDS_DIR / "kalshi_discovery.json", ODDS_DIR / "kalshi_prices.json"
    # a discovery newer than the kept prices brought prices of its own: they are the prices
    newer = f.exists() and (not k.exists() or f.stat().st_mtime > k.stat().st_mtime)
    km = kept("kalshi_prices", PRICES_MIN * 60,
              lambda: disc["markets"] if newer else kalshi_prices(disc["tickers"]), force=force or newer) \
        if disc.get("tickers") else None
    return {"pm": pm, "k_events": disc.get("events") or {}, "k_series": disc.get("series") or {},
            "k_markets": km or disc.get("markets") or [], "k_followed": len(disc.get("tickers") or []), "audit": audit()}
