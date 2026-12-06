"""ODDS (monitor.screens.odds): prediction markets as a source — events by theme (clean ones only, the rest under
REJECTED with why), the cursor event's outcomes, the day's movers, the same question on both venues, interest by
theme and the per-source audit; private, under the payload cap."""
import json

import pytest

from monitor.odds import sources
from monitor.screens import SCREENS, odds
from monitor.screens.base import Ctx
from tests.odds.test_model import k_market, pm_event, pm_market

LATER = "2027-03-01T00:00:00Z"


def gathered(pm=(), k_events=None, k_markets=()):
    return {"pm": list(pm), "k_events": k_events or {}, "k_series": {}, "k_markets": list(k_markets),
            "k_followed": len(k_markets),
            "audit": {"polymarket": {"fetched": "2026-12-06T12:00:00+00:00", "n": len(pm)},
                      "kalshi_prices": {"fetched": "2026-12-06T12:00:00+00:00", "n": 1, "error": "HTTPError: 429",
                                        "error_at": "2026-12-06T12:10:00+00:00"}}}


FED = pm_event([pm_market(item="25 bps increase", bid=0.96, ask=0.97, id="f1", d1=0.02),
                pm_market(item="No change", bid=0.02, ask=0.03, id="f2", d1=-0.02)],
               title="Fed Decision in December?", tags=("Economy", "Fed"), neg=True, id="fed")
WAR = pm_event([pm_market(q="Ceasefire by March?", bid=0.40, ask=0.42, d1=0.12, id="w1")],
               title="Ceasefire by March?", tags=("Geopolitics",), id="war")
DEAD = pm_event([pm_market(q="Will X?", vol=0, bid=0, ask=1, id="d1")], title="Will X?", tags=("Politics",), id="dead")
K_EV = {"KXFED": {"title": "Fed decision in Dec 2026?", "series_ticker": "KXFED", "category": "Economics",
                  "mutually_exclusive": True}}
K_MS = [k_market(ticker="KXFED-H25", event="KXFED", sub="Hike 25bps", bid="0.9000", ask="0.9200"),
        k_market(ticker="KXFED-H0", event="KXFED", sub="Fed maintains rate", bid="0.0500", ask="0.0700")]


@pytest.fixture
def payload(monkeypatch):
    def make(**kw):
        monkeypatch.setattr(sources, "gather", lambda force=False: gathered(**kw))
        part = odds.compute("quote", Ctx())
        p = odds.assemble({"quote": part}, {})
        json.dumps(p, allow_nan=False)
        return p
    return make


def panel(p, pid):
    return next(x for x in p["panels"] if x["id"] == pid)


def test_odds_is_a_private_typed_screen():
    s = SCREENS["ODDS"]
    assert s.public is False and s.fkey is None and s.tiers == ("quote",)


def test_clean_events_sit_in_their_theme_once_and_flagged_ones_under_rejected(payload):
    p = payload(pm=[FED, WAR, DEAD], k_events=K_EV, k_markets=K_MS)
    ev = panel(p, "events")
    assert ev["picks"][-1] == "REJECTED" and ev["pick"] == ev["picks"][0]
    keys = {v: [r["k"] for r in view["rows"]] for v, view in ev["views"].items()}
    assert keys["MACRO"] == ["PM:fed", "K:KXFED"] or keys["MACRO"] == ["K:KXFED", "PM:fed"]
    assert keys["GEOPOLITICS"] == ["PM:war"] and keys["REJECTED"] == ["PM:dead"]
    assert "POLITICS" not in ev["views"]                                   # a theme without a clean event: no view
    war = ev["views"]["GEOPOLITICS"]["rows"][0]
    assert war["p"] == 41.0 and war["d1"] == 12.0 and war["qc"] == "OK" and war["v"] == "PM"
    assert ev["views"]["REJECTED"]["rows"][0]["qc"] == "NO BOOK · STALE"


def test_outcomes_follow_the_event_cursor_with_the_book_sum(payload):
    p = payload(pm=[FED, WAR], k_events=K_EV, k_markets=K_MS)
    out = panel(p, "outcomes")
    assert out["follows"] == "events"
    fed = out["rows_by_key"]["PM:fed"]
    assert [r["o"] for r in fed["rows"]] == ["25 bps increase", "No change"]
    assert "Σ 99.0 %" in fed["context"] and "polymarket.com/event/" in fed["context"] and "2 MARKETS" in fed["context"]
    assert out["rows_by_key"]["PM:war"]["context"].startswith("1 MARKET ·")


def test_the_same_question_on_both_venues_shows_its_gap(payload):
    p = payload(pm=[FED], k_events=K_EV, k_markets=K_MS)
    rows = panel(p, "cross")["rows"]
    assert [(r["o"], r["pm"], r["k"], r["gap"]) for r in rows] == [
        ("25 bps increase = Hike 25bps", 96.5, 91.0, 5.5), ("No change = Fed maintains rate", 2.5, 6.0, -3.5)]


def test_movers_are_clean_markets_by_their_day_s_move(payload):
    p = payload(pm=[FED, WAR, DEAD])
    rows = panel(p, "movers")["rows"]
    assert [r["d1"] for r in rows] == [12.0, 2.0, -2.0]


def test_interest_bars_per_theme_and_venue_and_the_audit_says_what_failed(payload):
    p = payload(pm=[FED, WAR], k_events=K_EV, k_markets=K_MS)
    bars = {b["label"]: b["v"] for b in panel(p, "interest")["items"]}
    assert bars["MACRO · PM $"] == 100_000 and bars["MACRO · K CONTRACTS"] == 10_000
    q = {r["src"]: r for r in panel(p, "sources")["rows"]}
    assert "429" in q["KALSHI PRICES"]["state"] and q["POLYMARKET"]["state"] == "OK"
    assert q["KALSHI MARKETS LIST"]["n"] == 2                            # the markets it follows


def test_nothing_gathered_yet_is_said_not_blank(payload):
    p = payload()
    assert panel(p, "events")["views"]["REJECTED"]["rows"] == []
    assert "NO MARKET" in json.dumps(panel(p, "events"))


def test_many_events_stay_under_the_payload_cap_and_say_so(payload):
    many = [pm_event([pm_market(item=f"Candidate number {j} with a long name", id=f"{i}-{j}", bid=0.01 * (j % 9 + 1),
                                ask=0.01 * (j % 9 + 1) + 0.01) for j in range(30)],
                     title=f"A long-titled election number {i} somewhere in the world?", neg=True, id=str(i))
            for i in range(400)]
    p = payload(pm=many)
    assert len(json.dumps(p)) < 300_000
    assert "NOT SENT" in json.dumps(panel(p, "outcomes"))


def test_a_theme_lists_its_most_traded_events_up_to_a_cap_and_says_so(payload, monkeypatch):
    monkeypatch.setattr(odds, "THEME_N", 3)
    p = payload(pm=[pm_event([pm_market(q=f"Q{i}?", vol=1000 * (i + 2), id=f"m{i}")], title=f"Q{i}?", id=str(i))
                    for i in range(5)])
    view = panel(p, "events")["views"]["POLITICS"]
    assert view["title"] == "POLITICS · 3 OF 5" and [r["t"] for r in view["rows"]] == ["Q4?", "Q3?", "Q2?"]


def test_every_compute_keeps_the_days_markets_in_the_archive_clean_or_not(payload):
    import gzip
    payload(pm=[FED, DEAD])
    days = list((sources.ODDS_DIR / "archive").glob("*.jsonl.gz"))
    assert len(days) == 1
    rows = [json.loads(x) for x in gzip.decompress(days[0].read_bytes()).decode("utf-8").splitlines()[1:]]
    assert {r["id"]: r["clean"] for r in rows} == {"f1": True, "f2": True, "d1": False}


def test_sources_say_when_the_archive_last_kept_the_day_or_why_not():
    assert odds._kept({}) == "NONE YET"
    assert odds._kept({"fetched": "2026-12-07T21:00:00+00:00", "n": 9, "s": 1.0}) == "LAST KEPT 2026-12-07 21:00 UTC"
    failed = odds._kept({"fetched": "2026-12-07T21:00:00+00:00", "error": "OSError: disk full", "error_at": "2026-12-08T09:00:00+00:00"})
    assert failed.endswith("OSError: disk full") and failed.startswith("KEPT FROM")
