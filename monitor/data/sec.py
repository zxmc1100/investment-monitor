"""SEC EDGAR: what a filer's latest annual report (10-K, 20-F, 40-F) states about where it sells and who buys it —
revenue by geographic area and by major customer, as the company itself tags them in the report's XBRL (dimension
members as filed: "Greater China", "Customer A", a country code). Facts only: nothing estimated, nothing summed
across members (a company's areas may overlap: "United States" beside "Americas").

SEC's fair-access rule asks every client to name itself with a contact: requests carry settings `sec_user_agent`
and nothing is asked without it (SecUnavailable). Paced under SEC's 10 requests a second; each filing's answer is
kept in local/buffer/sec/ (a filing never changes), the ticker list for a week, a company's filing list a day."""
from __future__ import annotations

import json
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

from monitor import config
from monitor.data.files import write_text_atomic

DIR = config.BUFFER_DIR / "sec"
PACE_S = 0.15
ANNUAL = ("10-K", "20-F", "40-F")
REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
           "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "Revenue",
           "RevenueFromContractsWithCustomers")                  # us-gaap, then ifrs-full: first found wins
GEO_AXES = ("StatementGeographicalAxis", "GeographicalAreasAxis")
_last = 0.0


class SecUnavailable(Exception):
    """No sec_user_agent in settings.toml: SEC is not asked."""


def _get(url: str, timeout: float = 120) -> bytes:
    global _last
    ua = config.SETTINGS.get("sec_user_agent")
    if not ua:
        raise SecUnavailable("set sec_user_agent in input/settings.toml (SEC asks for a name and a contact)")
    time.sleep(max(0.0, _last + PACE_S - time.monotonic()))
    _last = time.monotonic()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": ua}), timeout=timeout) as r:
        return r.read()


def _cached(name: str, max_age_s: float | None, fetch) -> dict:
    p = DIR / name
    if p.is_file() and (max_age_s is None or time.time() - p.stat().st_mtime < max_age_s):
        return json.loads(p.read_text(encoding="utf-8"))
    out = fetch()
    p.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(p, json.dumps(out))
    return out


def tickers() -> dict[str, list]:
    """{TICKER: [cik, company title]} — every SEC filer's listed tickers (SEC's own list)."""
    def fetch():
        rows = json.loads(_get("https://www.sec.gov/files/company_tickers.json")).values()
        return {r["ticker"].upper(): [int(r["cik_str"]), r["title"]] for r in rows}
    return _cached("company_tickers.json", 7 * 86400, fetch)


def latest_annual(cik: int) -> dict | None:
    """The newest annual report in the company's filing list: form, accession, primary document, dates."""
    def fetch():
        return json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))["filings"]["recent"]
    r = _cached(f"sub_{cik}.json", 86400, fetch)
    for i, form in enumerate(r["form"]):
        if form in ANNUAL:
            return {"form": form, "acc": r["accessionNumber"][i], "doc": r["primaryDocument"][i],
                    "filed": r["filingDate"][i], "period": r["reportDate"][i], "cik": cik}
    return None


def _instance_url(f: dict) -> str:
    base = f"https://www.sec.gov/Archives/edgar/data/{f['cik']}/{f['acc'].replace('-', '')}/"
    items = json.loads(_get(base + "index.json"))["directory"]["item"]
    names = [i["name"] for i in items if i["name"].endswith(".xml")]
    pick = next((n for n in names if n.endswith("_htm.xml")), None) or next(
        (n for n in names if n != "FilingSummary.xml" and not re.search(r"_(cal|def|lab|pre)\.xml$", n)), None)
    if pick is None:
        raise ValueError(f"no XBRL instance in {base}")
    return base + pick


def breakdown(cik: int) -> dict | None:
    """The latest annual report's revenue by area and by major customer (see parse); None: no annual report."""
    f = latest_annual(cik)
    if f is None:
        return None
    return _cached(f"fy_{f['acc']}.json", None,
                   lambda: {**f, "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{f['acc'].replace('-', '')}/",
                            **parse(_get(_instance_url(f)))})


def _local(q: str) -> str:
    return q.split("}")[-1].split(":")[-1]


def _label(member: str) -> str:
    """A dimension member as words: "country:CN" → "CN", "aapl:GreaterChinaSegmentMember" → "Greater China"."""
    prefix, _, local = member.rpartition(":")
    if prefix == "country":
        return local
    local = re.sub(r"(Segment|Region|Geographic(al)?Area)?Member$", "", local)
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", local).replace(".", "").strip()


def parse(raw: bytes) -> dict:
    """An XBRL instance → the latest fiscal year's {"end", "unit", "total", "areas": [[label, value, % of total,
    is_country]], "customers": [[label, % of revenue]]}: revenue facts whose context carries exactly one geographic
    axis (areas) or a major-customer member (customers: the filed concentration %, else that revenue over total)."""
    root = ET.fromstring(raw)
    ctx: dict[str, dict] = {}
    for c in root.iter():
        if _local(c.tag) != "context":
            continue
        per = {_local(e.tag): (e.text or "").strip() for e in c.iter() if _local(e.tag) in ("startDate", "endDate")}
        dims = {_local(m.get("dimension", "")): (m.text or "").strip() for m in c.iter() if _local(m.tag) == "explicitMember"}
        if per.get("startDate") and per.get("endDate"):
            days = (date.fromisoformat(per["endDate"]) - date.fromisoformat(per["startDate"])).days
            if 300 <= days <= 400:                                     # a fiscal year, never a quarter
                ctx[c.get("id")] = {"end": per["endDate"], "dims": dims}
    units = {u.get("id"): _local("".join(e.text or "" for e in u.iter() if _local(e.tag) == "measure"))
             for u in root.iter() if _local(u.tag) == "unit"}
    rev: dict[str, list] = {}                                          # concept → [(context, value, unit)]
    pct: list = []
    for e in root:
        name, c = _local(e.tag), ctx.get(e.get("contextRef"))
        if c is None or e.text is None:
            continue
        try:
            v = float(e.text)
        except ValueError:
            continue
        if name in REVENUE:
            rev.setdefault(name, []).append((c, v, units.get(e.get("unitRef"))))
        elif name == "ConcentrationRiskPercentage1":
            pct.append((c, v))
    concept = next((k for k in REVENUE if any(not c["dims"] for c, _, _ in rev.get(k, []))), None)
    if concept is None:
        return {"end": None, "unit": None, "total": None, "areas": [], "customers": []}
    end = max(c["end"] for c, _, _ in rev[concept] if not c["dims"])
    total, unit = next((v, u) for c, v, u in rev[concept] if not c["dims"] and c["end"] == end)
    areas, buyers, seen = [], {}, set()
    for k in REVENUE:                                                  # the main concept first; others fill gaps
        for c, v, _ in rev.get(k, []):
            if c["end"] != end or len(c["dims"]) != 1:
                continue
            (axis, member), = c["dims"].items()
            if axis in GEO_AXES and member not in seen:
                seen.add(member)
                areas.append([_label(member), v, round(v / total * 100, 1) if total else None,
                              member.startswith("country:")])
            elif axis == "MajorCustomersAxis":
                buyers.setdefault(_label(member), round(v / total * 100, 1) if total else None)
    for c, v in pct:                                                   # the company's own % beats ours
        d = c["dims"]
        if c["end"] == end and "MajorCustomersAxis" in d and "Revenue" in d.get("ConcentrationRiskByBenchmarkAxis", ""):
            buyers[_label(d["MajorCustomersAxis"])] = round(v * 100 if v <= 1 else v, 1)
    return {"end": end, "unit": unit, "total": total, "areas": sorted(areas, key=lambda a: -a[1]),
            "customers": sorted(([k, v] for k, v in buyers.items() if v is not None), key=lambda x: -x[1])}
