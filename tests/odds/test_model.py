"""ODDS model (monitor.odds.model, pure): both venues read into one market record, each QC-flagged; events grouped
with a lead market; out-of-scope markets counted, never shown."""
import json
from datetime import datetime, timezone

from monitor.odds import model

NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
LATER = "2027-03-01T00:00:00Z"


def pm_market(q="Will it happen?", bid=0.60, ask=0.62, last=0.61, vol=50_000, liq=80_000, d1=0.05, end=LATER,
              outcomes=("Yes", "No"), item="", uma=None, **kw):
    return {"id": kw.pop("id", q), "question": q, "outcomes": json.dumps(list(outcomes)),
            "outcomePrices": json.dumps([str(last), str(round(1 - last, 3))]), "bestBid": bid, "bestAsk": ask,
            "lastTradePrice": last, "volume24hr": vol, "liquidityNum": liq, "oneDayPriceChange": d1, "endDate": end,
            "groupItemTitle": item, "umaResolutionStatus": uma, "active": True, "closed": False, **kw}


def pm_event(markets, title="An event", tags=("Politics",), neg=False, slug="an-event", **kw):
    return {"id": kw.pop("id", title), "title": title, "slug": slug, "negRisk": neg, "markets": markets,
            "tags": [{"label": t} for t in tags], **kw}


def k_market(ticker="KXA-1", event="KXA", bid="0.4000", ask="0.4400", last="0.4200", prev="0.3500", vol="5000",
             oi="20000", close=LATER, title="Will A happen?", sub="", **kw):
    return {"ticker": ticker, "event_ticker": event, "yes_bid_dollars": bid, "yes_ask_dollars": ask,
            "last_price_dollars": last, "previous_price_dollars": prev, "volume_24h_fp": vol, "open_interest_fp": oi,
            "close_time": close, "title": title, "yes_sub_title": sub, "status": "active", **kw}


K_EVENTS = {"KXA": {"title": "A event", "series_ticker": "KXA", "category": "Economics", "mutually_exclusive": False}}
K_SERIES = {"KXA": {"tags": ["Economy"]}}


def one(records):
    assert len(records) == 1, records
    return records[0]


def test_polymarket_price_is_the_mid_while_the_spread_is_tight():
    r = one(model.polymarket([pm_event([pm_market()])], NOW)[0])
    assert r["p"] == 0.61 and r["fl"] == [] and r["d1"] == 5.0 and r["v"] == "PM"


def test_a_wide_spread_shows_the_last_trade_and_is_flagged():
    r = one(model.polymarket([pm_event([pm_market(bid=0.20, ask=0.50, last=0.30)])], NOW)[0])
    assert r["p"] == 0.30 and "WIDE" in r["fl"]


def test_no_book_is_flagged():
    r = one(model.polymarket([pm_event([pm_market(bid=0, ask=1, last=0.30)])], NOW)[0])
    assert r["p"] == 0.30 and "NO BOOK" in r["fl"]


def test_a_last_trade_older_than_a_day_is_stale_and_little_trade_on_a_shallow_book_is_thin():
    stale = one(model.polymarket([pm_event([pm_market(vol=0, bid=0.2, ask=0.5)])], NOW)[0])
    quoted = one(model.polymarket([pm_event([pm_market(vol=0)])], NOW)[0])     # a tight, deep book is a live price
    shallow = one(model.polymarket([pm_event([pm_market(vol=0, liq=2_000)])], NOW)[0])
    thin = one(model.polymarket([pm_event([pm_market(vol=300, liq=2_000)])], NOW)[0])
    deep = one(model.polymarket([pm_event([pm_market(vol=300, liq=500_000)])], NOW)[0])
    assert stale["fl"] == ["WIDE", "STALE"] and quoted["fl"] == [] and shallow["fl"] == ["THIN"]
    assert thin["fl"] == ["THIN"] and deep["fl"] == []


def test_a_disputed_or_proposed_resolution_is_flagged():
    d = one(model.polymarket([pm_event([pm_market(uma="disputed")])], NOW)[0])
    p = one(model.polymarket([pm_event([pm_market(uma="proposed")])], NOW)[0])
    assert "DISPUTED" in d["fl"] and "RESOLVING" in p["fl"]


def test_out_of_scope_markets_are_counted_never_read():
    soon = pm_event([pm_market(end="2026-12-06T20:00:00Z")], title="Today")
    sport = pm_event([pm_market()], title="Game", tags=("Sports", "NFL"))
    weather = pm_event([pm_market()], title="Heat", tags=("Weather", "Daily Temperature"))
    recs, out = model.polymarket([soon, sport, weather], NOW)
    assert recs == [] and out == {"ENDS WITHIN A DAY": 1, "SPORTS · GAMES": 1, "WEATHER": 1}


def test_a_two_sided_market_that_is_not_yes_no_names_its_first_side():
    r = one(model.polymarket([pm_event([pm_market(q="Up or down?", outcomes=("Up", "Down"))])], NOW)[0])
    assert r["q"] == "Up or down? → UP"


def test_kalshi_price_change_and_units():
    r = one(model.kalshi(K_EVENTS, K_SERIES, [k_market()], NOW)[0])
    assert r["p"] == 0.42 and r["d1"] == 7.0 and r["vol"] == 5000 and r["oi"] == 20000 and r["v"] == "K"
    assert r["th"] == "MACRO" and r["fl"] == [] and r["url"] == "https://kalshi.com/markets/kxa"


def test_kalshi_without_a_book_or_a_day_old_price_has_no_change():
    r = one(model.kalshi(K_EVENTS, K_SERIES, [k_market(bid="0.0000", ask="1.0000", prev="0.0000", vol="0")], NOW)[0])
    assert r["d1"] is None and {"NO BOOK", "STALE"} <= set(r["fl"])


def test_kalshi_out_of_scope_category_and_intraday_markets_are_counted():
    ev = {**K_EVENTS, "KXS": {"title": "Game", "series_ticker": "KXS", "category": "Sports"}}
    recs, out = model.kalshi(ev, K_SERIES, [k_market(ticker="S-1", event="KXS"),
                                            k_market(close="2026-12-06T23:00:00Z")], NOW)
    assert recs == [] and out == {"SPORTS · GAMES": 1, "ENDS WITHIN A DAY": 1}


def test_themes_follow_tags_with_a_fixed_precedence():
    th = lambda *tags: model.pm_theme(tags)
    assert th("Politics", "Economy", "Fed") == "MACRO"
    assert th("Politics", "Geopolitics", "Iran") == "GEOPOLITICS"
    assert th("Politics", "Israel", "Global Elections") == "POLITICS"   # a vote, wherever it is
    assert th("Iran", "Israel", "Geopolitics", "Israel Election") == "GEOPOLITICS"   # Polymarket's own category first
    assert th("Oil", "Strait of Hormuz", "Geopolitics", "Economy") == "GEOPOLITICS"
    assert th("NCAA Football", "football") == "OTHER" and model.pm_out(["CFB", "football"]) == "SPORTS · GAMES"
    assert th("Crypto", "Politics") == "CRYPTO"
    assert th("Business", "Big Tech", "Earnings") == "COMPANIES"
    assert th("Science") == "OTHER"
    assert model.k_theme("Politics", ["International", "Iran"]) == "GEOPOLITICS"
    assert model.k_theme("Politics", ["Congress"]) == "POLITICS"
    assert model.k_theme("Financials", []) == "MACRO"
    assert model.k_theme("Companies", ["NVIDIA"]) == "COMPANIES"
    assert model.k_theme("Financials", ["NVIDIA", "Earnings & KPIs"]) == "COMPANIES"
    assert model.k_theme("Science and Technology", ["AI"]) == "COMPANIES"
    assert model.k_theme("Economics", ["Trade & tariffs"]) == "GEOPOLITICS"
    assert model.k_theme("Elections", ["International"]) == "POLITICS" and model.k_theme("Crypto", ["AI"]) == "CRYPTO"


def test_an_exclusive_event_leads_with_its_favourite():
    ev = pm_event([pm_market(q="A wins?", item="A", last=0.30, bid=0.29, ask=0.31, id="a"),
                   pm_market(q="B wins?", item="B", last=0.55, bid=0.54, ask=0.56, id="b")], neg=True)
    e = one(model.events(model.polymarket([ev], NOW)[0]))
    assert e["lead"]["q"] == "B" and e["signal"] and [m["q"] for m in e["markets"]] == ["B", "A"]


def test_an_exclusive_book_whose_bids_sum_over_one_is_flagged_arb():
    ev = pm_event([pm_market(item="A", bid=0.60, ask=0.62, id="a"), pm_market(item="B", bid=0.50, ask=0.52, id="b")],
                  neg=True)
    e = one(model.events(model.polymarket([ev], NOW)[0]))
    assert "ARB" in e["fl"] and not e["signal"]


def test_a_ladder_event_leads_with_its_most_traded_market():
    ev = pm_event([pm_market(q="By March?", vol=9_000, id="a"), pm_market(q="By June?", vol=90_000, id="b")])
    e = one(model.events(model.polymarket([ev], NOW)[0]))
    assert e["lead"]["q"] == "By June?" and e["vol"] == 99_000


def test_an_event_is_signal_only_while_its_lead_is_clean():
    ev = pm_event([pm_market(vol=0, bid=0, ask=1)])
    e = one(model.events(model.polymarket([ev], NOW)[0]))
    assert not e["signal"] and e["fl"] == ["NO BOOK", "STALE"]


def k_event(ticker, title, markets, excl=True, cat="Elections"):
    return ({ticker: {"title": title, "series_ticker": ticker, "category": cat, "mutually_exclusive": excl}},
            [k_market(ticker=f"{ticker}-{i}", event=ticker, **m) for i, m in enumerate(markets)])


def both(pm_events, *k):
    evs, ms = {}, []
    for e, m in k:
        evs.update(e)
        ms += m
    return model.events(model.polymarket(pm_events, NOW)[0] + model.kalshi(evs, {}, ms, NOW)[0])


def test_the_same_question_on_both_venues_is_paired_by_its_words_and_its_outcome():
    pm = pm_event([pm_market(item="Marine Le Pen", bid=0.39, ask=0.40, id="a"),
                   pm_market(item="Jordan Bardella", bid=0.19, ask=0.21, id="b")],
                  title="Next French Presidential Election", neg=True)
    k = k_event("KXFR", "Next French presidential election winner?", [
        {"sub": "Marine Le Pen", "bid": "0.4400", "ask": "0.4500"}, {"sub": "Édouard Philippe", "bid": "0.10", "ask": "0.12"}])
    rows = model.cross(both([pm], k))
    assert [(r["o"], r["pm"], r["k"], r["gap"]) for r in rows] == [("Marine Le Pen", 0.395, 0.445, -5.0)]
    assert rows[0]["pm_t"] == "Next French Presidential Election" and rows[0]["k_t"].startswith("Next French")


def test_questions_that_only_share_some_words_are_never_paired():
    pm = pm_event([pm_market(item="Jon Ossoff", id="a")], title="Democratic Presidential Nominee 2028", neg=True)
    k = k_event("KXR", "2028 Republican presidential nominee", [{"sub": "Jon Ossoff"}])
    assert model.cross(both([pm], k)) == []


def test_two_single_questions_pair_their_yes_and_far_apart_end_dates_never_pair():
    pm = pm_event([pm_market(q="Will China invade Taiwan by end of 2026?", end="2026-12-31T23:59:00Z")],
                  title="Will China invade Taiwan by end of 2026?")
    k = k_event("KXTW", "Will China invade Taiwan before 2027?", [{"sub": "Before 2027", "close": "2027-01-01T04:59:00Z"}],
                excl=False, cat="Politics")
    late = k_event("KXTW2", "Will China invade Taiwan before 2029?", [{"sub": "Before 2029", "close": "2029-01-01T04:59:00Z"}],
                   excl=False, cat="Politics")
    rows = model.cross(both([pm], k))
    assert len(rows) == 1 and rows[0]["k_t"] == "Will China invade Taiwan before 2027?"
    assert model.cross(both([pm], late)) == []


def test_central_bank_outcomes_named_differently_pair():
    pm = pm_event([pm_market(item="25 bps increase", id="a"), pm_market(item="No change", bid=0.01, ask=0.02, id="b")],
                  title="Fed Decision in December?", neg=True)
    k = k_event("KXFED", "Fed decision in Dec 2026?", [{"sub": "Hike >25bps", "bid": "0.01", "ask": "0.02"},
                                                       {"sub": "Hike 25bps", "bid": "0.96", "ask": "0.97"},
                                                       {"sub": "Fed maintains rate", "bid": "0.02", "ask": "0.03"}],
                cat="Economics")
    rows = model.cross(both([pm], k))
    assert sorted((r["o"], r["k_o"]) for r in rows) == [("25 bps increase", "Hike 25bps"), ("No change", "Fed maintains rate")]


def test_two_outcomes_one_venue_names_alike_are_never_paired():
    pm = pm_event([pm_market(item="Smith", id="a")], title="Mayor of Springfield", neg=True)
    k = k_event("KXM", "Mayor of Springfield", [{"sub": "Smith"}, {"sub": "smith"}])
    assert model.cross(both([pm], k)) == []


def test_a_ladder_of_deadlines_pairs_only_the_same_deadline():
    pm = pm_event([pm_market(item="December 31", end="2027-01-01T04:59:00Z")],
                  title="Will the US confirm that aliens exist by...?")
    k = k_event("KXAL", "Will the U.S. confirm that aliens exist?", [
        {"sub": "Before Jan 1, 2027", "close": "2027-01-01T04:59:00Z"},
        {"sub": "Before Jan 1, 2028", "close": "2028-01-01T04:59:00Z"}], excl=False, cat="Politics")
    rows = model.cross(both([pm], k))
    assert [(r["o"], r["k_o"]) for r in rows] == [("December 31", "Before Jan 1, 2027")]


def test_us_is_a_word_so_another_country_s_election_is_not_the_us_one():
    pm = pm_event([pm_market(item="Javier Milei", id="a")], title="Argentina Presidential Election Winner", neg=True)
    k = k_event("KXUS", "2028 U.S. Presidential Election winner?", [{"sub": "Javier Milei"}])
    assert model.cross(both([pm], k)) == []


def test_a_ladder_without_a_year_finds_its_year_in_the_deadlines():
    pm = pm_event([pm_market(item="December 12", end="2026-12-13T04:59:00Z", vol=90_000, id="a"),
                   pm_market(item="December 31, 2027", end="2028-01-01T04:59:00Z", id="b")],
                  title="Government shutdown by...?")
    k = k_event("KXGS", "Government shutdown in 2027?", [{"sub": "Yes", "close": "2028-01-01T04:59:00Z"}],
                excl=False, cat="Politics")
    assert [(r["o"], r["k_o"]) for r in model.cross(both([pm], k))] == [("December 31, 2027", "Yes")]


def test_clean_pairs_come_before_flagged_ones_whatever_their_gap():
    pm = pm_event([pm_market(item="Alpha", bid=0.50, ask=0.52, id="a"), pm_market(item="Beta", bid=0.30, ask=0.32, id="b")],
                  title="Who wins the cup final", neg=True)
    k = k_event("KXC", "Who wins the cup final", [{"sub": "Alpha", "bid": "0.10", "ask": "0.40", "last": "0.10"},
                                                    {"sub": "Beta", "bid": "0.25", "ask": "0.27"}])
    assert [(r["o"], bool(r["fl"])) for r in model.cross(both([pm], k))] == [("Beta", False), ("Alpha", True)]


def test_a_malformed_answer_reads_as_a_plain_question():
    r = one(model.polymarket([pm_event([pm_market(q="Odd?", outcomes=("Yes", "No"), bestBid="n/a") | {"outcomes": "[oops"}])],
                             NOW)[0])
    assert r["q"] == "Odd?" and r["p"] == 0.61


def test_numbers_that_are_not_numbers_are_none():
    assert model._f("nan") is None and model._f("inf") is None and model._f("0.5") == 0.5


def test_outcomes_sent_as_a_list_or_with_odd_names_still_read():
    r = one(model.polymarket([pm_event([pm_market(q="Who?") | {"outcomes": [3, "Other"]}])], NOW)[0])
    assert r["q"] == "Who? → 3"


def test_a_kalshi_market_never_traded_and_without_a_book_has_no_price():
    r = one(model.kalshi(K_EVENTS, K_SERIES, [k_market(bid="0.0000", ask="1.0000", last="0.0000", prev="0.0000")], NOW)[0])
    assert r["p"] is None


def test_kalshi_day_move_is_measured_on_the_price_shown():
    r = one(model.kalshi(K_EVENTS, K_SERIES, [k_market(previous_yes_bid_dollars="0.3000",
                                                       previous_yes_ask_dollars="0.3200")], NOW)[0])
    assert r["p"] == 0.42 and r["d1"] == 11.0                     # mid now 0.42, mid a day ago 0.31


def test_a_naive_end_time_reads_as_utc():
    r = one(model.polymarket([pm_event([pm_market(end="2027-03-01T00:00:00")])], NOW)[0])
    assert r["end"] == "2027-03-01"


def test_levels_with_decimals_or_titles_with_other_numbers_never_pair():
    pm = pm_event([pm_market(item="Under 2.5%", id="a")], title="US inflation in March", neg=True)
    k = k_event("KXI", "US inflation in March", [{"sub": "Under 5.2%"}], cat="Economics")
    assert model.cross(both([pm], k)) == []
    pm = pm_event([pm_market(q="Q", end=LATER)], title="Will Bitcoin reach $100k in December this year on any exchange?")
    k = k_event("KXB", "Will Bitcoin reach $150k in December this year on any exchange?", [{"sub": "Yes", "close": LATER}],
                excl=False, cat="Crypto")
    assert model.cross(both([pm], k)) == []


def test_a_title_match_without_a_common_market_leaves_the_event_free_for_the_next():
    pm = pm_event([pm_market(item="March 31", end="2027-04-01T04:00:00Z")], title="Hegseth out as Defense Secretary by")
    same_words = k_event("KX1", "Hegseth out as Defense Secretary", [{"sub": "Before 2029", "close": "2029-01-01T05:00:00Z"}],
                         excl=False, cat="Politics")
    real = k_event("KX2", "Hegseth out as Secretary of Defense", [{"sub": "Before Apr 1, 2027", "close": "2027-04-01T04:00:00Z"}],
                   excl=False, cat="Politics")
    assert [r["k_t"] for r in model.cross(both([pm], same_words, real))] == ["Hegseth out as Secretary of Defense"]
