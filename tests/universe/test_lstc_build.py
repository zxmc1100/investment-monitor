"""`python -m monitor universe refresh` — the universe from Lang & Schwarz's stock list. Fictional names; every
network step scripted (stock list, WKN → ISIN, ISIN → Yahoo ticker)."""
import json

import pandas as pd
import pytest

from monitor import __main__ as cli
from monitor.universe import lookup, lstc_build

META = ("ticker,name,sector,country,currency,slippage_bps,local_id,isin,home,delisting_date,med_turnover,exit_reason\n"
        "ALF.DE,Alpha Test,Industrials,Germany,EUR,5,A0TEST,DE000A0TEST1,ALF.DE,,1000.0,\n")
TR = "isin,name,country\nDE000A0TEST1,Alpha Test,DE\n"


def row(wkn, name, lid, bid=10.0, ask=10.1):
    return {"lstc_id": lid, "wkn": wkn, "name": name, "bid": bid, "ask": ask}


LIST = [row("A0TEST", "ALPHA TEST AG", "1"), row("B1TEST", "BETA INC.", "2", 20.0, 20.4),
        row("C2TEST", "GAMMA PLC", "3", None, 5.0), row("D3TEST", "DELTA FUND", "4")]
ISINS = {"B1TEST": "US0000BETA01", "C2TEST": "GB0000GAMMA2", "D3TEST": None}
TICKERS = {"US0000BETA01": "BETA", "GB0000GAMMA2": None}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "universe_meta.csv").write_text(META, encoding="utf-8")
    (tmp_path / "tr_universe.csv").write_text(TR, encoding="utf-8")
    return tmp_path


def go(root, listing=LIST, **kw):
    asked = {"isin": [], "search": []}

    def isin(w):
        asked["isin"].append(w)
        return ISINS[w]

    def search(i):
        asked["search"].append(i)
        return TICKERS[i]
    got = lstc_build.refresh(root, _list=listing if callable(listing) else lambda: listing, _isin=isin, _search=search, pace=0, **kw)
    return got, asked


def test_refresh_writes_the_list_seeded_and_cached(root):
    got, asked = go(root)
    assert got["written"] and asked["isin"] == ["B1TEST", "C2TEST", "D3TEST"]       # A0TEST: the meta's WKN
    assert asked["search"] == ["US0000BETA01", "GB0000GAMMA2"]                       # DE000A0TEST1: the meta's ticker
    df = pd.read_csv(root / "lstc_universe.csv", dtype=str)
    assert list(df.columns) == ["isin", "wkn", "name", "country", "lstc_id", "spread_bps"]
    by = df.set_index("isin")
    assert list(by.index) == ["DE000A0TEST1", "US0000BETA01", "GB0000GAMMA2"]        # DELTA: no ISIN, left out
    assert by.loc["DE000A0TEST1", "name"] == "Alpha Test" and by.loc["DE000A0TEST1", "country"] == "DE"
    assert by.loc["US0000BETA01", "name"] == "BETA INC." and by.loc["US0000BETA01", "country"] == "US"
    assert float(by.loc["US0000BETA01", "spread_bps"]) == pytest.approx(0.4 / 20.2 * 1e4)
    assert pd.isna(by.loc["GB0000GAMMA2", "spread_bps"])                             # no bid: no spread
    assert json.loads((root / "lstc_isins.json").read_text(encoding="utf-8"))["D3TEST"] == ""
    assert json.loads((root / "tr_ticker_map.json").read_text(encoding="utf-8")) == {
        "DE000A0TEST1": "ALF.DE", "US0000BETA01": "BETA", "GB0000GAMMA2": ""}
    again, asked = go(root)                                                         # everything cached: no ask
    assert again["written"] and asked == {"isin": [], "search": []}


def test_the_spread_comes_from_the_mid_session_quotes(root):
    got = lstc_build.refresh(root, _list=lambda: LIST, _isin=ISINS.get, _search=TICKERS.get, pace=0,
                             _quotes=lambda: {"US0000BETA01": (20.0, 20.02)})
    by = pd.read_csv(root / "lstc_universe.csv", dtype=str).set_index("isin")
    assert float(by.loc["US0000BETA01", "spread_bps"]) == pytest.approx(0.02 / 20.01 * 1e4)       # the quote file
    assert float(by.loc["DE000A0TEST1", "spread_bps"]) == pytest.approx(0.1 / 10.05 * 1e4)        # else the list


def test_an_exited_names_ticker_is_no_seed(root):
    (root / "universe_meta.csv").write_text(META + "OLD.US,Old,Unknown,USA,USD,5,,US0000BETA01,OLD.US,,1.0,delisted\n",
                                             encoding="utf-8")
    _, asked = go(root)
    assert "US0000BETA01" in asked["search"]


def test_max_asks_caps_the_network_and_a_partial_first_list_waits(root):
    got, asked = go(root, max_asks=2)
    assert len(asked["isin"]) + len(asked["search"]) == 2 and got["asks"] == 2
    assert not got["written"] and "run it again" in got["reason"] and not (root / "lstc_universe.csv").exists()
    got, _ = go(root)                                              # resumes from the caches: the whole list
    assert got["written"]


def test_an_unreachable_list_is_a_refusal_not_a_crash(root):
    def down():
        raise EOFError("Compressed file ended before the end-of-stream marker was reached")
    got, _ = go(root, listing=down)
    assert not got["written"] and "unreachable" in got["reason"]


def test_a_shrunken_list_is_refused(root):
    go(root)
    before = (root / "lstc_universe.csv").read_text(encoding="utf-8")
    got, _ = go(root, listing=LIST[:1])
    assert not got["written"] and "90 %" in got["reason"]
    assert (root / "lstc_universe.csv").read_text(encoding="utf-8") == before


def test_an_empty_answer_is_refused(root):
    got, _ = go(root, listing=[])
    assert not got["written"] and not (root / "lstc_universe.csv").exists()


def test_a_failed_ask_is_not_cached(root):
    def isin(w):
        raise OSError("down")
    got = lstc_build.refresh(root, _list=lambda: LIST, _isin=isin, _search=lambda i: None, pace=0)
    assert "B1TEST" not in json.loads((root / "lstc_isins.json").read_text(encoding="utf-8"))
    assert not got["written"] and "run it again" in got["reason"]                # search down: never a stub list


def test_lookup_reads_the_lstc_list(root):
    go(root)
    df = lookup.load_universe(root)
    assert set(df["ticker"]) == {"ALF.DE", "BETA"} and "spread_bps" in df.columns
    assert lookup.liquid(5, root) == ["ALF.DE", "BETA"]                             # tightest spread first
    assert lookup.info("BETA", root)["name"] == "BETA INC."


def test_cli(root, monkeypatch, capsys):
    monkeypatch.setattr(lstc_build.config, "UNIVERSE_DIR", root)
    monkeypatch.setattr(lstc_build, "refresh", lambda *a, **kw: {"written": False, "reason": "no", "rows": 0,
                                                                "asks": 0, "new_isins": 0, "new_tickers": 0})
    assert cli.main(["universe", "refresh"]) == 1
    assert cli.main(["universe", "bogus"]) == 2


def test_an_isin_named_ticker_is_asked_again(root):
    """An old map's `<ISIN>.SG` line (Yahoo's Stuttgart line named after the ISIN: no fundamentals, no history to
    speak of) is no ticker: asked again, and Yahoo's hits skip such lines."""
    (root / "tr_ticker_map.json").write_text('{"US0000BETA01": "US0000BETA01.SG"}', encoding="utf-8")
    _, asked = go(root)
    assert "US0000BETA01" in asked["search"]
    assert json.loads((root / "tr_ticker_map.json").read_text(encoding="utf-8"))["US0000BETA01"] == "BETA"
    hits = [{"symbol": "IT0003549422.SG"}, {"symbol": "sl.mi"}]
    assert lstc_build.pick_symbol(hits) == "SL.MI" and lstc_build.pick_symbol(hits[:1]) is None


def test_a_refusal_stops_the_questions_and_keeps_the_answers(root):
    """L&S answering 403 (it blocked a long run once, 2026-12-05): no further question that run — never a hammering —
    the answers so far kept, the list not replaced, the reason says to come back later."""
    from urllib.error import HTTPError
    asked = []

    def isin(w):
        asked.append(w)
        if w == "B1TEST":
            return ISINS[w]
        raise HTTPError("https://www.ls-tc.de/", 403, "Forbidden", {}, None)
    got = lstc_build.refresh(root, _list=lambda: LIST, _isin=isin, _search=lambda i: TICKERS.get(i), pace=0)
    assert asked == ["B1TEST", "C2TEST"] and not got["written"] and "403" in got["reason"] and "later" in got["reason"]
    assert json.loads((root / "lstc_isins.json").read_text(encoding="utf-8")) == {"B1TEST": "US0000BETA01"}
