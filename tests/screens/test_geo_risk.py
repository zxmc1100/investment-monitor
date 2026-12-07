"""GEO COUNTRIES: the RISK words rank WAR, CONFLICT, VIOLENCE, TENSE, SANCTIONED (the owner, 2026-12-07), and the RISK
column sorts by that rank, never A → Z (CONFLICT had sorted last, under SANCTIONED)."""
from monitor.screens import geo as screen
from monitor.tui.cmd import sort_by, sort_rows


def test_tense_outranks_sanctioned():
    assert screen.RISKS == ("WAR", "CONFLICT", "VIOLENCE", "TENSE", "SANCTIONED", None)
    assert screen._risk({"regimes": ["a"], "us": [], "gpr": 95}) == "TENSE"
    assert screen._risk({"regimes": ["a"], "us": [], "gpr": 50}) == "SANCTIONED"
    assert screen._risk({"regimes": [], "us": [], "deaths": 150, "gpr": 99}) == "VIOLENCE"


def test_the_risk_column_sorts_by_severity_in_both_directions_and_no_risk_stays_last():
    n = lambda name, **k: {"name": name, "deaths": None, "held": None, "univ": None, **k}
    nodes = {"A": n("Sanc", regimes=["r"]), "B": n("Calm"), "C": n("Conf", wh=1), "D": n("Viol", deaths=200),
             "E": n("Tense", gpr=95), "F": n("War", wh=2)}
    p = screen._countries(nodes, held=False)
    key = sort_by(p["cols"], "risk")
    assert key == "sev"
    assert [r["risk"] for r in sort_rows(p["rows"], key, "desc")] == ["WAR", "CONFLICT", "VIOLENCE", "TENSE", "SANCTIONED", None]
    assert [r["risk"] for r in sort_rows(p["rows"], key, "asc")] == ["SANCTIONED", "TENSE", "VIOLENCE", "CONFLICT", "WAR", None]


def test_the_country_table_offers_a_find_field():
    p = screen._countries({"A": {"name": "Calm", "deaths": None, "held": None, "univ": None}}, held=False)
    assert p["find"] == "FIND A COUNTRY · ISO OR NAME"


def test_the_country_table_writes_names_short_and_finds_them_by_the_full_one():
    # the owner: a compact panel — Republic → Rep., UAE, USA; Island → I. and Territory → Ter. as Natural Earth already does
    s = screen.short_name
    assert s("United Arab Emirates") == "UAE" and s("United States of America") == "USA" and s("United Kingdom") == "UK"
    assert s("Dominican Republic") == "Dominican Rep." and s("Central African Republic") == "C. African Rep."
    assert s("Heard I. and McDonald Is.") == "Heard & McDonald Is."
    assert s("Trinidad and Tobago") == "Trinidad & Tobago" and s("Saint Lucia") == "St. Lucia"
    assert s("Norfolk Island") == "Norfolk I." and s("Cayman Islands") == "Cayman Is."
    assert s("U.S. Virgin Is.") == "US Virgin Is." and s("Niger") == "Niger"
    p = screen._countries({"ARE": {"name": "United Arab Emirates", "deaths": None, "held": None, "univ": None},
                           "NER": {"name": "Niger", "deaths": None, "held": None, "univ": None}}, held=False)
    by = {r["iso"]: r for r in p["rows"]}
    assert by["ARE"]["name"] == "UAE" and by["ARE"]["_find"] == "United Arab Emirates"
    assert "_find" not in by["NER"]                             # nothing to add when the name is already short
