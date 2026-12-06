"""UNIV <ISO>: every live broker name of one country, most traded first within its labelled budget, beside what
GEO's sources state about the country."""
import json

import pandas as pd

from monitor.screens import univ


def _universe(n_deu: int) -> pd.DataFrame:
    rows = [{"ticker": f"D{i}.DE", "name": f"Name {i}", "country": "Germany", "sector": "Industrials" if i else float("nan"),
             "med_turnover": 1e6 * (i + 1), "spread_bps": 12.4, "live": True} for i in range(n_deu)]
    rows += [{"ticker": "DEAD.DE", "name": "Dead", "country": "Germany", "sector": "x", "med_turnover": 9e12,
              "spread_bps": 1, "live": False},
             {"ticker": "F1.PA", "name": "French", "country": "FR", "sector": "x", "med_turnover": 5e6,
              "spread_bps": 3, "live": True}]
    return pd.DataFrame(rows)


def test_a_country_lists_its_live_names_most_traded_first_with_its_facts(monkeypatch):
    monkeypatch.setattr(univ.lookup, "load_universe", lambda: _universe(3))
    monkeypatch.setattr(univ.geo, "facts", lambda: {"asof": {"ofac": "2026-12-06", "us_tariffs": "2026-12-06"},
                                                    "countries": {"DEU": {"us_sanctions": [], "us_tariffs":
                                                        {"n": 7, "add": [20.0, 20.0], "flat": [10.0, 15.0]}}}})
    part = univ.compute("daily", None, "DEU")
    assert [r["tkr"] for r in part["names"]] == ["D2.DE", "D1.DE", "D0.DE"]       # live only, most traded first
    assert part["names"][-1]["sector"] is None and part["names"][0]["turn"] == 3.0
    out = univ.assemble({"daily": part}, {}, "DEU")
    facts, names = out["panels"]
    assert facts["rows"] == [{"_i": 6, "fact": "US TARIFF HEADINGS", "value": "7, +20 %, FLAT 10–15 %",
                              "src": "USITC 2026-12-06"}]
    assert names["enter"] == "SEC {key}" and len(names["rows"]) == 3
    assert "3 LIVE NAMES" in out["context"]["text"]
    json.dumps(out, allow_nan=False)                                               # strict JSON


def test_more_names_than_the_budget_are_labelled(monkeypatch):
    monkeypatch.setattr(univ.lookup, "load_universe", lambda: _universe(4000))
    monkeypatch.setattr(univ.geo, "facts", lambda: {"asof": {}, "countries": {}})
    out = univ.assemble({"daily": univ.compute("daily", None, "DEU")}, {}, "DEU")
    shown = len(out["panels"][1]["rows"])
    assert 0 < shown < 4000 and f"{shown} OF 4000 LIVE NAMES" in out["context"]["text"]
    assert len(json.dumps(out)) < 300_000
    assert out["panels"][0]["rows"] == [] and univ.accept(None, "DEU") and not univ.accept(None, "XXX")


def test_mine_marks_held_before_watched_by_ticker_or_the_same_company():
    rows = [{"tkr": "ACME", "name": "Acme Corp"}, {"tkr": "BOLT", "name": "Bolt Industries"},
            {"tkr": "CRAN", "name": "Crane Holdings"}, {"tkr": "DUNE", "name": "Dune Mining"}]
    out = univ.mark(rows, held={"ACM.F": "Acme Corp", "DUNE": "Dune Mining"}, watched={"BOLT": "", "DUNE": "Dune Mining"})
    assert [r.get("mine") for r in out] == ["HELD", "WATCHED", None, "HELD"]
    assert univ.mark(rows, {}, {}) == rows


def test_each_critical_good_a_country_exports_is_one_fact_with_its_share_and_rank():
    rows = univ.fact_rows({"supply": [("Chips (integrated circuits)", 12.34, 3)]}, {"supply": "2024"})
    assert rows == [{"_i": 13, "fact": "EXPORTS: CHIPS (INTEGRATED CIRCUITS)", "value": "12.3 % OF REPORTED · #3",
                     "src": "COMTRADE 2024"}]


def test_trade_defence_and_retaliation_are_facts_with_their_sources():
    g = {"trade_defence": {"on": 30, "who": [["IND", 20], ["USA", 10]], "by": 5, "at": [["CHN", 5]], "as_eu": True},
         "retaliation": [{"action": "Section 232 Steel and Aluminum", "rates": "25%", "since": "2025-03-13",
                          "state": "PARTLY SUSPENDED", "note": "…"}]}
    rows = univ.fact_rows(g, {"wto_ad": "2026-06-30", "us_retaliation": "2026-12-06"})
    assert [(r["fact"], r["value"], r["src"]) for r in rows] == [
        ("WTO MEASURES ON ITS GOODS", "30 SINCE 1995 · IND 20 · USA 10", "WTO TO 2026-06-30"),
        ("ITS OWN WTO MEASURES", "5 (AS THE EU) · CHN 5", "WTO TO 2026-06-30"),
        ("RETALIATES VS US: SECTION 232 STEEL AND ALUMINUM", "25% · SINCE 2025-03-13 · PARTLY SUSPENDED", "ITA 2026-12-06")]
