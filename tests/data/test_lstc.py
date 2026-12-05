"""monitor.data.lstc — Lang & Schwarz's public stock list, search and quote files, parsed. Fictional fixtures; the
network seam `_get` is scripted per test (unscripted, the suite's autouse fixture makes it raise)."""
from datetime import datetime, timezone

import pytest

from monitor.data import lstc

ROW = ('<tr><td>{wkn}</td><td><a href="/en/stock/{id}">{name}</a></td><td>{bid}</td><td>{ask}</td>'
       '<td>-&nbsp;€</td><td>0.00&nbsp;%</td><td>+1.00&nbsp;%</td><td>12:00:00</td><td></td></tr>')


def page(*rows) -> str:
    head = ('<table><tr><th>Local ID</th><th>Name</th><th>Bid</th><th>Ask</th><th>Diff.</th><th>Diff.%</th>'
            '<th>Perf. 1Y</th><th>Time</th><th></th></tr>')
    return ('<html><body><module id="filterresult" data-rpc="/x">' + head
            + "".join(ROW.format(**r) for r in rows) + "</table></module></body></html>")


A = {"wkn": "A0TEST", "id": "111", "name": "ALPHA TEST AG", "bid": "40.2000&nbsp;€", "ask": "41.4000&nbsp;€"}
B = {"wkn": "B1TEST", "id": "222", "name": "BETA &amp; CO. INC.", "bid": "-&nbsp;€", "ask": "1,234.5000&nbsp;€"}
C = {"wkn": "C2TEST", "id": "333", "name": "GAMMA PLC", "bid": "0.3040&nbsp;€", "ask": "0.3240&nbsp;€"}


def script(monkeypatch, answers: dict):
    """_get answers from `answers` (url → str); any other url raises like a dead network."""
    asked = []

    def get(url, timeout=30):
        asked.append(url)
        if url not in answers:
            raise OSError(f"unscripted {url}")
        return answers[url].encode("utf-8")
    monkeypatch.setattr(lstc, "_get", get)
    return asked


def test_unscripted_network_raises():
    with pytest.raises(OSError):
        lstc._get("https://www.ls-tc.de/en/")


def test_parse_stock_page():
    rows = lstc.parse_stock_page(page(A, B))
    assert rows == [{"lstc_id": "111", "wkn": "A0TEST", "name": "ALPHA TEST AG", "bid": 40.2, "ask": 41.4},
                    {"lstc_id": "222", "wkn": "B1TEST", "name": "BETA & CO. INC.", "bid": None, "ask": 1234.5}]
    assert lstc.parse_stock_page("<html>maintenance</html>") == []


def test_stock_list_stops_when_a_page_brings_nothing_new(monkeypatch):
    url = lstc.URL_LIST.format
    asked = script(monkeypatch, {url(page=1): page(A, B), url(page=2): page(C), url(page=3): page(C)})
    got = lstc.stock_list(pace=0)
    assert [r["wkn"] for r in got] == ["A0TEST", "B1TEST", "C2TEST"] and len(asked) == 3


def test_parse_search_takes_the_stock_with_that_wkn():
    text = ('[{"isin":"XS0000000001","wkn":"A0TEST","categorySymbol":"BND"},'
            '{"isin":"DE000A0TEST1","wkn":"A0TEST","categorySymbol":"STK"},'
            '{"isin":"DE000ZZZZZZ9","wkn":"ZZZZZZ","categorySymbol":"STK"}]')
    assert lstc.parse_search(text, "A0TEST") == "DE000A0TEST1"
    assert lstc.parse_search(text, "Q9TEST") is None
    assert lstc.parse_search("not json", "A0TEST") is None


def test_isin_of(monkeypatch):
    script(monkeypatch, {lstc.URL_SEARCH.format(q="A0TEST"):
                         '[{"isin":"DE000A0TEST1","wkn":"A0TEST","categorySymbol":"STK"}]'})
    assert lstc.isin_of("A0TEST") == "DE000A0TEST1"


QUOTES = ('"DE000A0TEST1";"40.2";"41.4";"100";"100";"2026-06-30 12:00:00.001"\n'
          '"US0000000002";"0";"10.0";"0";"0";"2026-06-30 12:00:00.002"\n'
          'garbage line\n'
          '"IE0000000003";"9.98";"10.02";"5";"5";"2026-06-30 12:00:00.003"\n')


def test_parse_quotes():
    assert lstc.parse_quotes(QUOTES) == {"DE000A0TEST1": (40.2, 41.4), "IE0000000003": (9.98, 10.02)}


@pytest.mark.parametrize("hm, want", [((5, 0), "063000"), ((23, 59), "215500"), ((12, 7), "120500"),
                                       ((6, 30), "063000"), ((21, 55), "215500")])
def test_slot(hm, want):
    assert lstc.slot(datetime(2026, 6, 30, *hm, tzinfo=timezone.utc)) == want


def test_day_moves(monkeypatch):
    q = lstc.URL_QUOTES.format
    script(monkeypatch, {q(day="", slot="120500"): "", q(day="", slot="120000"): QUOTES,
                         q(day="yesterday", slot="215500"):
                         '"DE000A0TEST1";"39.9";"40.1";"1";"1";"2026-06-29 21:55:00.000"\n'})
    got = lstc.day_moves({"DE000A0TEST1", "IE0000000003"}, datetime(2026, 6, 30, 12, 7, tzinfo=timezone.utc))
    a = got["DE000A0TEST1"]
    assert a["mid"] == pytest.approx(40.8) and a["prev"] == pytest.approx(40.0)
    assert a["day"] == pytest.approx(0.02) and a["spread_bps"] == pytest.approx(1.2 / 40.8 * 1e4)
    assert "IE0000000003" not in got                   # no close yesterday: no day move, never a guess


def test_day_moves_none_without_a_side(monkeypatch):
    q = lstc.URL_QUOTES.format
    asked = script(monkeypatch, {q(day="", slot="120000"): QUOTES})          # every yesterday slot unanswered
    assert lstc.day_moves({"DE000A0TEST1"}, datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc)) is None
    assert sum("yesterday" in u for u in asked) == 7                        # 215500 then 6 earlier, no more
    asked = script(monkeypatch, {})
    assert lstc.day_moves({"DE000A0TEST1"}, datetime(2026, 6, 30, 5, 0, tzinfo=timezone.utc)) is None
    assert asked == []                                                        # before the open: never asked


def test_day_moves_falls_back_to_stored_closes_when_yesterday_has_no_file(monkeypatch):
    script(monkeypatch, {lstc.URL_QUOTES.format(day="", slot="120000"): QUOTES})
    got = lstc.day_moves({"DE000A0TEST1"}, datetime(2026, 6, 30, 12, 0, tzinfo=timezone.utc),
                         fallback_prev={"DE000A0TEST1": 40.0})
    assert got["DE000A0TEST1"]["day"] == pytest.approx(0.02) and got["DE000A0TEST1"]["prev"] == 40.0
