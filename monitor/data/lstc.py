"""Lang & Schwarz (ls-tc.de / ls-x.de) public data — the venue Trade Republic routes its orders to.

Three sources, all plain HTTP (no key, no login), every parser pure; `_get` is the one network call:
- the stock list (`stock_list`): ~117 pages of 100 stocks — WKN, name, bid / ask, L&S's own instrument id;
- the search (`isin_of`): a WKN → its ISIN;
- the quote files (`quotes`, `day_moves`): every instrument's bid / ask every 5 minutes, today's and yesterday's,
  slots 06:30–21:55 UTC (07:30–22:55 in Frankfurt), weekends too — a file outside the session is empty (a Saturday
  quotes ~09:00–12:25 UTC only) or, in a session's tail, quotes a few of L&S's own products: the newest quote of a
  stock is the last file of the day's one run that quotes the stocks asked for. "yesterday" is not always the day
  before (a Saturday's held Thursday's quotes, 2026-12-05): its quotes' date is checked; it is a log of every quote
  that day (8–27 MB gzipped), so it is downloaded once per L&S day per process.
L&S's trade files are too sparse to measure liquidity (a big US stock can show no trade in a day): not used.
"""
from __future__ import annotations

import gzip
import html
import http.client
import json
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote
from urllib.request import Request, urlopen

from monitor import config
from monitor.data.files import write_text_atomic

URL_LIST = "https://www.ls-tc.de/en/stock-filter?page={page}"
URL_SEARCH = "https://www.ls-tc.de/_rpc/json/.lstc/instrument/search/main?q={q}&"
URL_QUOTES = "https://www.ls-x.de/_rpc/json/.lstc/instrument/list/lstcpretrades{day}?time={slot}"
UA = "Mozilla/5.0 (compatible; investment-monitor)"
FIRST, LAST = "063000", "215500"               # the first and last quote slot of a day (UTC)
NEAR = 3                                       # slots tried 5 minutes apart past an unpublished newest file
RECHECK_S = 3600                               # a "yesterday" of the wrong day is asked again after this
_PREV: dict[str, tuple[dict, float]] = {}      # L&S day → (yesterday's mids, when asked): the one kept
PREV_FILE = config.BUFFER_DIR / "lstc_prev.json"  # ... and on disk: a restarted server asks the file once a day


def _get(url: str, timeout: float = 30) -> bytes:
    req = Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
    with urlopen(req, timeout=timeout) as r:
        body = r.read()
        return gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body


# ── the stock list ───────────────────────────────────────────────────────────────────────────────────────────────
def _text(cell: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", cell)).replace("\xa0", " ").strip()


def _price(cell: str) -> float | None:
    s = _text(cell).replace("€", "").replace(",", "").strip()
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v > 0 else None


def parse_stock_page(page: str) -> list[dict]:
    """The rows of one stock-filter page: {lstc_id, wkn, name, bid, ask} (a price shown as "-" is None)."""
    i = page.find('id="filterresult"')
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page[i:] if i >= 0 else "", re.S):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        link = re.search(r'href="/en/stock/([^"/?#]+)"', tr)
        if len(cells) < 4 or not link:
            continue
        wkn, name = _text(cells[0]), _text(cells[1])
        if wkn and name:
            out.append({"lstc_id": link.group(1), "wkn": wkn, "name": name,
                        "bid": _price(cells[2]), "ask": _price(cells[3])})
    return out


def stock_list(pace: float = 0.5, max_pages: int = 400) -> list[dict]:
    """Every stock on L&S's list, page by page until a page brings no stock not seen yet. Network."""
    seen, out = set(), []
    for n in range(1, max_pages + 1):
        rows = [r for r in parse_stock_page(_get(URL_LIST.format(page=n)).decode("utf-8", "replace"))
                if r["lstc_id"] not in seen]
        if not rows:
            break
        seen.update(r["lstc_id"] for r in rows)
        out += rows
        time.sleep(pace)
    return out


# ── WKN → ISIN ───────────────────────────────────────────────────────────────────────────────────────────────────
def parse_search(text: str, wkn: str) -> str | None:
    """The ISIN of the stock (category STK) whose WKN is `wkn` among the search hits, else None."""
    try:
        hits = json.loads(text)
    except ValueError:
        return None
    for h in hits if isinstance(hits, list) else []:
        if (isinstance(h, dict) and str(h.get("wkn", "")).upper() == wkn.upper()
                and h.get("categorySymbol") == "STK" and h.get("isin")):
            return str(h["isin"]).upper()
    return None


def isin_of(wkn: str) -> str | None:
    """A WKN → its ISIN by L&S's search. Network (raises when unreachable)."""
    return parse_search(_get(URL_SEARCH.format(q=quote(wkn))).decode("utf-8", "replace"), wkn)


# ── quotes ───────────────────────────────────────────────────────────────────────────────────────────────────────
def parse_quotes(text: str) -> dict[str, tuple[float, float]]:
    """{isin: (bid, ask)} from one quote file; a line without a positive bid and ask is left out."""
    out = {}
    for line in text.splitlines():
        f = [x.strip().strip('"') for x in line.split(";")]
        if len(f) < 3:
            continue
        try:
            bid, ask = float(f[1]), float(f[2])
        except ValueError:
            continue
        if bid > 0 and ask > 0:
            out[f[0].upper()] = (bid, ask)
    return out


def slot(now_utc: datetime) -> str:
    """The quote slot for `now`: rounded down to 5 minutes, kept within the day's first and last slot."""
    s = now_utc.strftime("%H") + f"{now_utc.minute // 5 * 5:02d}00"
    return min(max(s, FIRST), LAST)


def quote_day(text: str) -> str | None:
    """The date (YYYY-MM-DD) of a quote file's newest timestamp, else None."""
    days = {f[:10] for line in text.splitlines() if len(f := line.rsplit(";", 1)[-1].strip().strip('"')) >= 10
            and f[4] == "-" and f[:4].isdigit()}
    return max(days) if days else None


def _file(day: str, at: str) -> tuple[dict[str, tuple[float, float]], str | None]:
    try:
        text = _get(URL_QUOTES.format(day=day, slot=at)).decode("utf-8", "replace")
    except (OSError, ValueError, EOFError, http.client.HTTPException):       # EOFError: a truncated gzip
        return {}, None
    return parse_quotes(text), quote_day(text)


def quotes(day: str, at: str) -> dict[str, tuple[float, float]]:
    """One quote file (`day` "" = today, "yesterday"); an unpublished or unreachable one is empty. Network."""
    return _file(day, at)[0]


def _newest(day: str, start: str, isins: set[str]) -> tuple[dict, str | None]:
    """The newest quote file at or before `start` of the session — one that quotes at least half of `isins` (a
    session's tail quotes a few of L&S's own products only): the NEAR slots before it (a file not published yet), then
    back an hour at a time to one and halving the hour after it (a day's session is one unbroken run of files).
    ~20 asks at most, never before FIRST. (quotes, their date)."""
    step, first, none = timedelta(minutes=5), datetime.strptime(FIRST, "%H%M%S"), ({}, None)

    def ask(t: datetime) -> tuple[dict, str | None]:
        q, d = _file(day, t.strftime("%H%M%S"))
        return (q, d) if q and 2 * len(isins & q.keys()) >= len(isins) else none
    hi = datetime.strptime(start, "%H%M%S")
    for _ in range(NEAR + 1):
        if hi < first:
            return none
        got = ask(hi)
        if got[0]:
            return got
        hi -= step
    hi += step                                     # the earliest slot found empty
    lo = hi - timedelta(hours=1)
    while lo >= first and not (got := ask(lo))[0]:
        hi, lo = lo, lo - timedelta(hours=1)
    if not got[0]:
        return none
    while hi - lo > step:                          # lo has quotes, hi is empty: the session's end lies between
        mid = lo + (hi - lo) // step // 2 * step
        q = ask(mid)
        lo, hi, got = (mid, hi, q) if q[0] else (lo, mid, got)
    return got


def _previous(today: str | None, isins: set[str]) -> dict[str, float]:
    """The day before `today`'s last mids from L&S's "yesterday" file — {} when that file holds another day (a
    weekend's can hold the day before the day before). Kept per L&S day: asked once, a wrong day again hourly."""
    kept = _PREV.get(today or "")
    if kept and (kept[0] or time.monotonic() - kept[1] < RECHECK_S):
        return kept[0]
    try:
        disk = json.loads(PREV_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        disk = {}
    if today and disk.get("day") == today and isins <= set(disk.get("asked") or ()):
        return {i: m for i, m in disk["mids"].items() if i in isins}
    q, d = _newest("yesterday", LAST, isins)
    want = (date.fromisoformat(today) - timedelta(days=1)).isoformat() if today else None
    mids = {i: (b + a) / 2 for i, (b, a) in q.items()} if q and d == want else {}
    _PREV.clear()
    _PREV[today or ""] = (mids, time.monotonic())
    if mids:
        write_text_atomic(PREV_FILE, json.dumps({"day": today, "asked": sorted(isins), "mids": mids}))
    return mids


def day_moves(isins: set[str], now_utc: datetime) -> dict | None:
    """{isin: {day, mid, prev, spread_bps}} for `isins`: the newest published quote today against yesterday's last.
    None before the day's first slot or when either side has nothing — a "yesterday" file empty or of an older day
    included: then nobody gets a day move, never one against an older base. Network."""
    if now_utc.strftime("%H%M%S") < FIRST:
        return None
    now, today = _newest("", slot(now_utc), isins)
    if not now:
        return None
    then = _previous(today, isins)
    if not then:
        return None
    out = {}
    for i in isins:
        if i in now and then.get(i):
            (b, a), prev = now[i], then[i]
            mid = (b + a) / 2
            out[i] = {"day": mid / prev - 1, "mid": mid, "prev": prev, "spread_bps": (a - b) / mid * 1e4}
    return out
