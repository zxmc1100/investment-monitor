"""Lang & Schwarz (ls-tc.de / ls-x.de) public data — the venue Trade Republic routes its orders to.

Three sources, all plain HTTP (no key, no login), every parser pure; `_get` is the one network call:
- the stock list (`stock_list`): ~117 pages of 100 stocks — WKN, name, bid / ask, L&S's own instrument id;
- the search (`isin_of`): a WKN → its ISIN;
- the quote files (`quotes`, `day_moves`): every instrument's bid / ask every 5 minutes, today's and yesterday's,
  slots 06:30–21:55 UTC (07:30–22:55 in Frankfurt), weekends too.
L&S's trade files are too sparse to measure liquidity (a big US stock can show no trade in a day): not used.
"""
from __future__ import annotations

import gzip
import html
import json
import re
import time
from datetime import datetime, timedelta
from urllib.parse import quote
from urllib.request import Request, urlopen

URL_LIST = "https://www.ls-tc.de/en/stock-filter?page={page}"
URL_SEARCH = "https://www.ls-tc.de/_rpc/json/.lstc/instrument/search/main?q={q}&"
URL_QUOTES = "https://www.ls-x.de/_rpc/json/.lstc/instrument/list/lstcpretrades{day}?time={slot}"
UA = "Mozilla/5.0 (compatible; investment-monitor)"
FIRST, LAST = "063000", "215500"               # the first and last quote slot of a day (UTC)
TODAY_BACK, YESTERDAY_BACK = 3, 6              # earlier slots tried past an empty (unpublished) file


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


def quotes(day: str, at: str) -> dict[str, tuple[float, float]]:
    """One quote file (`day` "" = today, "yesterday"); an unpublished or unreachable one is empty. Network."""
    try:
        return parse_quotes(_get(URL_QUOTES.format(day=day, slot=at)).decode("utf-8", "replace"))
    except (OSError, ValueError):
        return {}


def _newest(day: str, start: str, back: int) -> dict:
    t = datetime.strptime(start, "%H%M%S")
    for _ in range(back + 1):
        got = quotes(day, t.strftime("%H%M%S"))
        if got:
            return got
        t -= timedelta(minutes=5)
        if t.strftime("%H%M%S") < FIRST:
            break
    return {}


def day_moves(isins: set[str], now_utc: datetime, fallback_prev: dict[str, float] | None = None) -> dict | None:
    """{isin: {day, mid, prev, spread_bps}} for `isins`: the newest published quote today against yesterday's last.
    `fallback_prev` ({isin: mid}, the last mids of an earlier day the caller kept) stands in when yesterday has no
    file (a holiday; L&S serves only today's and yesterday's). None before the day's first slot or when either side
    has nothing (then nobody gets a day move). Network."""
    if now_utc.strftime("%H%M%S") < FIRST:
        return None
    now = _newest("", slot(now_utc), TODAY_BACK)
    if not now:
        return None
    then = {i: (b + a) / 2 for i, (b, a) in _newest("yesterday", LAST, YESTERDAY_BACK).items()} or fallback_prev
    if not then:
        return None
    out = {}
    for i in isins:
        if i in now and then.get(i):
            (b, a), prev = now[i], then[i]
            mid = (b + a) / 2
            out[i] = {"day": mid / prev - 1, "mid": mid, "prev": prev, "spread_bps": (a - b) / mid * 1e4}
    return out
