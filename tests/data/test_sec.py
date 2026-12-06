"""SEC EDGAR: an annual report's revenue by area and by major customer, as the company tags them."""
from monitor.data import sec
from monitor.screens import sec as screen

REAL_GET = sec._get                                                   # before conftest's offline stub

NS = ('xmlns="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
      'xmlns:us-gaap="http://fasb.org/us-gaap/2025" xmlns:iso4217="http://www.xbrl.org/2003/iso4217"')


def _ctx(cid, start, end, *dims):
    m = "".join(f'<xbrldi:explicitMember dimension="{a}">{b}</xbrldi:explicitMember>' for a, b in dims)
    seg = f"<segment>{m}</segment>" if dims else ""
    return (f'<context id="{cid}"><entity><identifier scheme="x">1</identifier>{seg}</entity><period>'
            f"<startDate>{start}</startDate><endDate>{end}</endDate></period></context>")


def _fact(name, cid, v, unit="usd"):
    return f'<us-gaap:{name} contextRef="{cid}" unitRef="{unit}" decimals="-6">{v}</us-gaap:{name}>'


def test_areas_and_customers_of_the_latest_fiscal_year_as_filed():
    geo = "srt:StatementGeographicalAxis"
    raw = f"""<xbrl {NS}><unit id="usd"><measure>iso4217:USD</measure></unit>
      {_ctx("fy", "2025-01-01", "2025-12-31")}{_ctx("fy0", "2024-01-01", "2024-12-31")}{_ctx("q4", "2025-10-01", "2025-12-31")}
      {_ctx("us", "2025-01-01", "2025-12-31", (geo, "country:US"))}
      {_ctx("gc", "2025-01-01", "2025-12-31", (geo, "acme:GreaterChinaSegmentMember"))}
      {_ctx("us0", "2024-01-01", "2024-12-31", (geo, "country:US"))}
      {_ctx("ca", "2025-01-01", "2025-12-31", ("srt:MajorCustomersAxis", "acme:CustomerAMember"),
             ("us-gaap:ConcentrationRiskByBenchmarkAxis", "us-gaap:RevenueFromContractWithCustomerMember"))}
      {_ctx("car", "2025-01-01", "2025-12-31", ("srt:MajorCustomersAxis", "acme:CustomerBMember"),
             ("us-gaap:ConcentrationRiskByBenchmarkAxis", "us-gaap:AccountsReceivableMember"))}
      {_fact("RevenueFromContractWithCustomerExcludingAssessedTax", "fy", 1000)}
      {_fact("RevenueFromContractWithCustomerExcludingAssessedTax", "fy0", 800)}
      {_fact("RevenueFromContractWithCustomerExcludingAssessedTax", "q4", 300)}
      {_fact("RevenueFromContractWithCustomerExcludingAssessedTax", "us", 600)}
      {_fact("RevenueFromContractWithCustomerExcludingAssessedTax", "us0", 500)}
      {_fact("Revenues", "gc", 250)}
      {_fact("ConcentrationRiskPercentage1", "ca", "0.22", "pure")}
      {_fact("ConcentrationRiskPercentage1", "car", "0.40", "pure")}</xbrl>"""
    f = sec.parse(raw.encode())
    assert (f["end"], f["unit"], f["total"]) == ("2025-12-31", "USD", 1000.0)
    assert f["areas"] == [["US", 600.0, 60.0, True], ["Greater China", 250.0, 25.0, False]]
    assert f["customers"] == [["Customer A", 22.0]]                   # receivables concentration is not revenue


def test_no_sec_user_agent_asks_nothing(monkeypatch):
    monkeypatch.setattr(sec, "_get", REAL_GET)                         # refuses before any network
    monkeypatch.setitem(sec.config.SETTINGS, "sec_user_agent", "")
    assert screen._filing("ACME", "Acme")["error"].startswith("SET SEC_USER_AGENT")


def test_a_frankfurt_line_finds_its_filer_by_name_one_company_with_two_tickers(monkeypatch):
    monkeypatch.setattr(sec, "tickers", lambda: {"ACME": [42, "ACME SE"], "ACMGF": [42, "ACME SE"], "ACX": [7, "Acxiom"]})
    asked = []
    monkeypatch.setattr(sec, "breakdown", lambda cik: asked.append(cik) or {"form": "20-F"})
    assert screen._filing("AC1.DE", "Acme") == {"form": "20-F"} and asked == [42]
    assert screen._filing("ACX", "whatever") == {"form": "20-F"} and asked == [42, 7]     # its own ticker first


def test_the_panels_say_why_they_are_empty():
    a, b = screen._business({}, 6)
    assert a["rows"] == [] and a["empty"].startswith("NO SEC FILER") and (a["n"], b["n"]) == (6, 7)
    f = {"form": "10-K", "filed": "2026-02-01", "end": "2025-12-31", "unit": "USD",
         "areas": [["CN", 2e9, 20.0, True]], "customers": []}
    a, b = screen._business(f, 4)
    assert a["rows"][0]["area"] == "China" and a["rows"][0]["rev"] == 2000 and a["cols"][1]["label"] == "REVENUE USD M"
    assert b["empty"] == "NO CUSTOMER NAMED AS A SHARE OF REVENUE" and "10-K FILED 2026-02-01" in a["context"]["text"]
