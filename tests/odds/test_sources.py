"""ODDS sources (monitor.odds.sources): Polymarket and Kalshi asked through the one network call `_get` (scripted here),
kept in ODDS_DIR (tmp, tests/conftest.py), a failed ask keeping the last good answer and recording the error."""
import json
from urllib.parse import parse_qs, urlparse

import pytest

from monitor.odds import sources

LATER, SOON = "2027-03-01T00:00:00Z", "2000-01-01T00:00:00Z"


def route(table):
    """A fake _get: the first (path, {param: value}) rule matching the URL answers (a dict/list → JSON bytes)."""
    asked = []

    def get(url, timeout=60):
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        asked.append((u.path, q))
        for path, want, answer in table:
            if u.path.endswith(path) and all(q.get(k) == v for k, v in want.items()):
                return json.dumps(answer(q) if callable(answer) else answer).encode()
        raise OSError(f"unscripted {url}")
    get.asked = asked
    return get


def pm_event(i, **kw):
    return {"id": str(i), "title": f"E{i}", "slug": f"e{i}", "description": "long text " * 50, "tags": [{"label": "Politics", "id": "2"}],
            "markets": [{"id": f"m{i}", "question": "Q?", "description": "long", "bestBid": 0.4, "bestAsk": 0.42,
                         "volume24hr": 1000, "clobTokenIds": "[...]"}], **kw}


def test_polymarket_reads_pages_until_a_short_one_and_keeps_only_what_the_model_reads(monkeypatch):
    pages = {"0": [pm_event(i) for i in range(sources.PM_PAGE)], str(sources.PM_PAGE): [pm_event(999)]}
    get = route([("/events", {}, lambda q: pages.get(q["offset"], []))])
    monkeypatch.setattr(sources, "_get", get)
    evs = sources.polymarket()
    assert len(evs) == sources.PM_PAGE + 1 and len(get.asked) == 2
    assert get.asked[0][1]["exclude_tag_id"] == "1" and get.asked[0][1]["order"] == "volume24hr"
    assert "description" not in evs[0] and "description" not in evs[0]["markets"][0]
    assert evs[0]["tags"] == [{"label": "Politics"}] and evs[0]["markets"][0]["bestBid"] == 0.4


def k_series(t, vol, cat="Economics", freq="monthly", tags=("Economy",)):
    return {"ticker": t, "volume_fp": str(vol), "category": cat, "frequency": freq, "tags": list(tags), "title": t}


def k_market(t, series, close=LATER, oi="10", vol="0"):
    return {"ticker": t, "event_ticker": f"{series}-E", "close_time": close, "yes_bid_dollars": "0.40",
            "open_interest_fp": oi, "volume_24h_fp": vol, "rules_primary": "long", "status": "active"}


def test_kalshi_discovery_follows_the_most_traded_open_series_of_each_category_read(monkeypatch):
    monkeypatch.setattr(sources, "K_SERIES_N", 2)
    events = [{"event_ticker": f"{s}-E", "series_ticker": s, "category": c, "title": s, "mutually_exclusive": True}
              for s, c in (("BIG", "Economics"), ("MID", "Economics"), ("SMALL", "Economics"), ("FAST", "Economics"),
                           ("GAME", "Sports"), ("BIG", "Financials"))]
    get = route([
        ("/events", {"cursor": "p2"}, {"events": events[2:], "cursor": ""}),
        ("/events", {}, {"events": events[:2], "cursor": "p2"}),
        ("/series", {"category": "Financials"}, {"series": [k_series("BIG", 9e6, cat="Financials")]}),
        ("/series", {"category": "Economics"}, {"series": [
            k_series("BIG", 9e6), k_series("MID", 5e6), k_series("SMALL", 1e3), k_series("FAST", 8e9, freq="fifteen_min"),
            k_series("CLOSED", 7e9)]}),
        ("/series", {}, {"series": []}),
        ("/markets", {"series_ticker": "BIG"}, {"markets": [k_market("BIG-1", "BIG"), k_market("BIG-2", "BIG", SOON)],
                                                "cursor": ""}),
        ("/markets", {"series_ticker": "MID"}, {"markets": [k_market("MID-1", "MID"),
                                                            k_market("MID-DEAD", "MID", oi="0.00")], "cursor": ""}),
    ])
    monkeypatch.setattr(sources, "_get", get)
    d = sources.kalshi_discover()
    # the 2 most traded open series, BIG once though Kalshi lists it under two categories; BIG-2 ends, MID-DEAD never held
    assert d["tickers"] == ["BIG-1", "MID-1"]
    assert set(d["events"]) == {"BIG-E", "MID-E", "SMALL-E", "FAST-E"}    # Sports never read
    assert d["series"]["BIG"] == {"tags": ["Economy"], "category": "Economics", "volume": 9e6, "frequency": "monthly"}
    assert {q.get("category") for p, q in get.asked if p.endswith("/series")} == {"Economics", "Financials"}
    assert "rules_primary" not in d["markets"][0]


def test_kalshi_prices_ask_the_followed_tickers_in_batches(monkeypatch):
    monkeypatch.setattr(sources, "K_BATCH", 2)
    get = route([("/markets", {}, lambda q: {"markets": [k_market(t, "S") for t in q["tickers"].split(",")]})])
    monkeypatch.setattr(sources, "_get", get)
    ms = sources.kalshi_prices(["A", "B", "C"])
    assert [m["ticker"] for m in ms] == ["A", "B", "C"] and [q["tickers"] for _, q in get.asked] == ["A,B", "C"]


def test_a_kept_answer_younger_than_its_ttl_is_not_asked_again(monkeypatch):
    calls = []
    assert sources.kept("x", 600, lambda: calls.append(1) or {"a": 1}) == {"a": 1}
    assert sources.kept("x", 600, lambda: calls.append(1) or {"a": 2}) == {"a": 1} and len(calls) == 1
    assert sources.kept("x", 600, lambda: {"a": 3}, force=True) == {"a": 3}
    assert sources.audit()["x"]["fetched"]


def test_a_failed_ask_keeps_the_last_good_answer_and_records_the_error():
    sources.kept("y", 0, lambda: [1, 2])

    def refused():
        raise OSError("HTTP 429")
    assert sources.kept("y", 0, refused) == [1, 2]
    a = sources.audit()["y"]
    assert a["fetched"] and "HTTP 429" in a["error"] and a["n"] == 2


def test_a_first_ask_that_fails_gives_none():
    def refused():
        raise OSError("down")
    assert sources.kept("z", 0, refused) is None and "down" in sources.audit()["z"]["error"]
    assert sources.kept("z", 0, lambda: pytest.fail("asked again within the retry time")) is None


def test_get_reads_a_gzip_answer(monkeypatch):
    import gzip

    class R:
        status, headers = 200, {"Content-Encoding": "gzip"}
        def read(self): return gzip.compress(b'{"ok": 1}')
        def __enter__(self): return self
        def __exit__(self, *a): return False
    seen = {}
    monkeypatch.setattr(sources.urllib.request, "urlopen", lambda req, **kw: seen.update(h=dict(req.header_items())) or R())
    assert json.loads(sources.real_get("https://x/y")) == {"ok": 1}
    assert seen["h"]["Accept-encoding"] == "gzip" and seen["h"]["User-agent"] == sources.UA


def test_prices_are_not_asked_again_right_after_a_discovery_brought_them(monkeypatch):
    disc = {"events": {}, "series": {}, "tickers": ["A"], "markets": [k_market("A", "S")]}
    monkeypatch.setattr(sources, "polymarket", lambda: [])
    monkeypatch.setattr(sources, "kalshi_discover", lambda: disc)
    monkeypatch.setattr(sources, "kalshi_prices", lambda t: pytest.fail("asked again"))
    g = sources.gather()
    assert [m["ticker"] for m in g["k_markets"]] == ["A"] and sources.audit()["kalshi_prices"]["n"] == 1


def test_an_empty_answer_is_a_failure_and_keeps_the_last_good_one():
    sources.kept("e", 0, lambda: [1])
    assert sources.kept("e", 0, lambda: []) == [1] and "empty" in sources.audit()["e"]["error"]


def test_a_failed_source_is_not_asked_again_before_its_retry_time(monkeypatch):
    sources.kept("r", 0, lambda: [1], now=1000)

    def refused():
        raise OSError("HTTP 429")
    sources.kept("r", 0, refused, now=2000)
    calls = []
    assert sources.kept("r", 0, lambda: calls.append(1) or [2], now=2000 + 60) == [1] and calls == []
    assert sources.kept("r", 0, lambda: calls.append(1) or [2], now=2000 + 60, force=True) == [2]
    sources.kept("r", 0, refused, now=3000)
    assert sources.kept("r", 0, lambda: [3], now=3000 + sources.RETRY_MIN * 60 + 1) == [3]


def test_a_corrupt_kept_file_reads_as_nothing():
    sources.ODDS_DIR.mkdir(parents=True, exist_ok=True)
    (sources.ODDS_DIR / "c.json").write_text("{oops", encoding="utf-8")

    def refused():
        raise OSError("down")
    assert sources.kept("c", 0, refused) is None


def test_a_cursor_that_never_ends_stops_at_the_page_cap(monkeypatch):
    monkeypatch.setattr(sources, "MAX_PAGES", 3)
    monkeypatch.setattr(sources, "K_PACE_S", 0)
    get = route([("/events", {}, {"events": [{"event_ticker": "X"}], "cursor": "same"})])
    monkeypatch.setattr(sources, "_get", get)
    assert len(sources._pages("/events", {}, "events")) == 3


def test_odd_numbers_and_naive_times_do_not_break_the_discovery(monkeypatch):
    monkeypatch.setattr(sources, "K_PACE_S", 0)
    events = [{"event_ticker": "S-E", "series_ticker": "S", "category": "Economics", "title": "S"}]
    get = route([("/events", {}, {"events": events, "cursor": ""}),
                 ("/series", {}, {"series": [k_series("S", "n/a")]}),
                 ("/markets", {}, {"markets": [k_market("S-1", "S", close="2027-03-01T00:00:00", oi="lots", vol="5")],
                                   "cursor": ""})])
    monkeypatch.setattr(sources, "_get", get)
    assert sources.kalshi_discover()["tickers"] == ["S-1"]


def test_a_discovery_that_follows_nothing_is_a_failure(monkeypatch):
    monkeypatch.setattr(sources, "K_PACE_S", 0)
    monkeypatch.setattr(sources, "_get", route([("/events", {}, {"events": [], "cursor": ""})]))
    with pytest.raises(OSError):
        sources.kalshi_discover()


def test_a_discovery_newer_than_the_kept_prices_brings_the_prices(monkeypatch):
    import os
    sources.kept("kalshi_prices", 600, lambda: [k_market("OLD", "S")])
    p = sources.ODDS_DIR / "kalshi_prices.json"
    os.utime(p, (p.stat().st_mtime - 120, p.stat().st_mtime - 120))     # two minutes old: inside its ttl
    disc = {"events": {}, "series": {}, "tickers": ["NEW"], "markets": [k_market("NEW", "S")]}
    monkeypatch.setattr(sources, "polymarket", lambda: [])
    monkeypatch.setattr(sources, "kalshi_discover", lambda: disc)
    monkeypatch.setattr(sources, "kalshi_prices", lambda t: pytest.fail("asked"))
    assert [m["ticker"] for m in sources.gather()["k_markets"]] == ["NEW"]


def _rec(i, fl=()):
    return {"v": "PM", "ev": f"PM:{i}", "et": "E", "id": str(i), "q": "Q", "p": 0.4, "bid": 0.39, "ask": 0.41, "d1": 1.0,
            "vol": 5000.0, "oi": 20000.0, "end": "2027-03-01", "th": "MACRO", "x": False, "fl": list(fl),
            "url": "https://polymarket.com/event/x"}


def _day(p):
    import gzip
    lines = [json.loads(x) for x in gzip.decompress(p.read_bytes()).decode("utf-8").splitlines()]
    return lines[0], lines[1:]


def test_each_utc_day_keeps_every_market_with_its_flags_and_whether_its_event_was_clean():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 7, 21, 0, tzinfo=timezone.utc)
    p = sources.keep_day([_rec(1), _rec(2, ["WIDE"])], {"PM:1"}, {"polymarket": {"fetched": "2026-12-07T20:55:00+00:00", "n": 2}}, now)
    assert p == sources.ODDS_DIR / "archive" / "2026-12-07.jsonl.gz"
    head, rows = _day(p)
    assert head == {"at": "2026-12-07T21:00:00+00:00", "fetched": {"polymarket": "2026-12-07T20:55:00+00:00"}}
    assert [(r["id"], r["clean"], r["fl"]) for r in rows] == [("1", True, []), ("2", False, ["WIDE"])]
    assert "url" not in rows[0] and rows[0]["p"] == 0.4
    assert sources.audit()["archive"]["n"] == 2


def test_the_days_file_is_its_last_snapshot_with_new_prices_and_a_new_day_starts_a_new_file():
    from datetime import datetime, timedelta, timezone
    t = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    p = sources.keep_day([_rec(1)], set(), {}, t)
    assert sources.keep_day([_rec(2)], set(), {}, t + timedelta(minutes=5)) is None        # no newer prices: kept
    assert [r["id"] for r in _day(p)[1]] == ["1"]
    sources.keep_day([_rec(3)], set(), {}, t + timedelta(minutes=sources.PRICES_MIN))
    assert [r["id"] for r in _day(p)[1]] == ["3"]
    q = sources.keep_day([_rec(4)], set(), {}, t + timedelta(days=1))
    assert q.name == "2026-12-08.jsonl.gz" and [r["id"] for r in _day(p)[1]] == ["3"]


def test_nothing_to_keep_or_a_failed_write_never_replaces_a_day_nor_raises(monkeypatch):
    from datetime import datetime, timezone
    t = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    assert sources.keep_day([], set(), {}, t) is None and not (sources.ODDS_DIR / "archive").exists()

    def full(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(sources, "write_bytes_durable", full)
    assert sources.keep_day([_rec(1)], set(), {}, t) is None
    assert sources.audit()["archive"]["error"] == "OSError: disk full"
