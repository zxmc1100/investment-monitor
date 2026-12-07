"""Pure parsers: one per source, the raw bytes geo.sources keeps in, plain data out. Every country they name is
matched to ISO-3 by geo.world.iso3; a name that matches none is returned (`unmatched`), never dropped silently —
the AUDIT view lists them."""
from __future__ import annotations

import ast
import base64
import csv
import io
import json
import math
import re
import zipfile
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import shapely
from shapely.geometry import shape
import xlrd

from monitor.geo import blocs, lerc, world

VIOLENCE = {1: "STATE", 2: "NON-STATE", 3: "ONE-SIDED"}
CONFLICT_TYPE = {1: "EXTRASYSTEMIC", 2: "INTERSTATE", 3: "INTRASTATE", 4: "INTERNATIONALIZED"}
INCOMPAT = {1: "TERRITORY", 2: "GOVERNMENT", 3: "BOTH"}
HELD_FILLS = {"#a52714", "#880e4f"}            # DeepStateMap: occupied, occupied before 2022
CONTESTED_FILLS = {"#bcaaa4", "#bdbdbd"}       # DeepStateMap: status unknown
CELL = 1.0                                     # event cells on the map, degrees


def _iso(name, unmatched: set) -> str | None:
    iso = world.iso3(name)
    if iso is None and name not in (None, ""):
        unmatched.add(str(name))
    return iso


def _flat(geom: dict) -> dict:
    """Drop a third coordinate (DeepStateMap's KML carries altitude)."""
    def strip(c):
        return [strip(x) for x in c] if c and isinstance(c[0], list) else c[:2]
    return {"type": geom["type"], "coordinates": strip(geom["coordinates"])}


# ── DeepStateMap ─────────────────────────────────────────────────────────────

def deepstate(raw: bytes) -> dict:
    """{asof, areas: [{kind: held|contested, holder, claimant, name, geometry}]} — only DeepStateMap's occupied
    and unknown-status polygons (its editorial layers — 'occupied Karelia' and the like — are left out)."""
    j = json.loads(raw)
    areas = []
    for f in j.get("map", {}).get("features", []):
        g, p = f.get("geometry") or {}, f.get("properties") or {}
        if g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        fill = str(p.get("fill") or "").lower()
        kind = "held" if fill in HELD_FILLS else "contested" if fill in CONTESTED_FILLS else None
        if kind is None:
            continue
        geom = world.simplify(_flat(g))
        if geom is None:
            continue
        name = str(p.get("name") or "").split("///")
        name = (name[1] if len(name) > 1 else name[0]).strip() or "Occupied"
        areas.append({"kind": kind, "holder": "RUS" if kind == "held" else None, "claimant": "UKR",   # its "unknown
                      "name": "Grey zone" if kind == "contested" else name, "geometry": geom})          # status": no one's
    by: dict[tuple, list] = {}                  # its pieces of one status (26 "Occupied" ones) as one area
    for a in areas:
        by.setdefault((a["kind"], a["name"]), []).append(a)
    areas = [{**g[0], "geometry": world._geojson(shapely.union_all([shape(x["geometry"]) for x in g]))} for g in by.values()]
    ts = j.get("id")
    asof = datetime.fromtimestamp(ts, timezone.utc).date().isoformat() if isinstance(ts, int) and ts > 1e9 else None
    return {"asof": asof, "areas": areas}


# ── UCDP ─────────────────────────────────────────────────────────────────────

EVENT_COLS = ["id", "type_of_violence", "conflict_new_id", "conflict_name", "side_a", "side_b", "country",
              "latitude", "longitude", "best", "date_start"]


def ucdp_events(raw: bytes) -> dict:
    """This year's events → per country, per conflict, map cells, monthly deaths. Deaths = UCDP's best estimate."""
    df = pd.read_csv(io.BytesIO(raw), usecols=lambda c: c in EVENT_COLS or c == "where_prec",
                     low_memory=False).drop_duplicates("id")
    df["day"] = pd.to_datetime(df["date_start"], errors="coerce")
    df = df.dropna(subset=["day"])
    for c in ("best", "latitude", "longitude", "type_of_violence", "conflict_new_id"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["latitude", "longitude", "conflict_new_id"])
    df["best"] = df["best"].fillna(0)
    unmatched: set = set()
    names = {n: _iso(n, unmatched) for n in df["country"].dropna().unique()}
    df["iso"] = df["country"].map(names)
    last = df["day"].max()
    recent = df[df["day"] > last - pd.Timedelta(days=90)]
    countries = {}
    for iso, g in df.dropna(subset=["iso"]).groupby("iso"):
        by = g.groupby("type_of_violence")["best"].sum()
        r = recent[recent["iso"] == iso]
        countries[iso] = {"events": int(len(g)), "deaths": int(g["best"].sum()),
                          "deaths_90d": int(r["best"].sum()), "last": g["day"].max().date().isoformat(),
                          **{VIOLENCE[k].lower(): int(v) for k, v in by.items() if k in VIOLENCE}}
    conflicts = []
    for cid, g in df.groupby("conflict_new_id"):
        r = recent[recent["conflict_new_id"] == cid]
        monthly = g.groupby(g["day"].dt.to_period("M"))["best"].sum()
        conflicts.append({"id": int(cid), "name": str(g["conflict_name"].iloc[0]),
                          "violence": VIOLENCE.get(int(g["type_of_violence"].iloc[0]), "?"),
                          "countries": sorted({i for i in g["iso"].dropna()}),
                          "events": int(len(g)), "deaths": int(g["best"].sum()), "deaths_90d": int(r["best"].sum()),
                          "last": g["day"].max().date().isoformat(),
                          "monthly": {str(k): int(v) for k, v in monthly.items()}})
    conflicts.sort(key=lambda c: -c["deaths"])
    df["clat"] = (np.floor(df["latitude"] / CELL) + 0.5) * CELL
    df["clon"] = (np.floor(df["longitude"] / CELL) + 0.5) * CELL
    cells = []
    for (lat, lon), g in df.groupby(["clat", "clon"]):
        top = g.groupby("conflict_name")["best"].sum().idxmax()
        cells.append({"lon": round(float(lon), 2), "lat": round(float(lat), 2), "deaths": int(g["best"].sum()),
                      "events": int(len(g)), "last": g["day"].max().date().isoformat(), "top": str(top),
                      "iso": next(iter(g["iso"].dropna()), None)})
    return {"first": df["day"].min().date().isoformat(), "last": last.date().isoformat(),
            "countries": countries, "conflicts": conflicts, "cells": cells, "groups": groups(df),
            "unmatched": sorted(unmatched)}


# where UCDP's non-state fighting is between criminal organisations (Brazil's factions, Ecuador's gangs, the maras,
# the cartels), not communal clashes: both sides of it count where a group is active
CRIME = {"MEX", "GTM", "HND", "SLV", "CRI", "PAN", "DOM", "JAM", "TTO", "VEN", "ECU", "PER", "BOL", "BRA", "PRY", "ARG", "CHL"}


def groups(df: pd.DataFrame) -> list[list]:
    """Where each formally organised armed group fought: [lon, lat, group, iso3] for every event placed within 25 km
    or its district (where_prec ≤ 3) — the rebel side of a state-based conflict, or the group in one-sided violence;
    in CRIME both gangs of a fight between them ("GDE, PCC": each). Other non-state fighting is left out (UCDP counts
    informal communal groups there), and so are unnamed groups."""
    if "where_prec" not in df:
        return []
    prec = pd.to_numeric(df["where_prec"], errors="coerce") <= 3
    who = df["side_b"].where(df["type_of_violence"] == 1, df["side_a"].where(df["type_of_violence"] == 3))
    keep = prec & who.notna() & df["iso"].notna() & ~who.fillna("").str.startswith(("Government of", "XXX"))
    gang = prec & (df["type_of_violence"] == 2) & df["iso"].isin(CRIME)
    rows = [(x, y, g, i) for x, y, g, i in zip(df.loc[keep, "longitude"], df.loc[keep, "latitude"], who[keep], df.loc[keep, "iso"])]
    rows += [(x, y, f"{a},{b}", i) for x, y, a, b, i in zip(df.loc[gang, "longitude"], df.loc[gang, "latitude"],
                                                             df.loc[gang, "side_a"], df.loc[gang, "side_b"], df.loc[gang, "iso"])]
    return [[round(float(x), 3), round(float(y), 3), n, i] for x, y, g, i in rows
            for n in (re.split(r"\s*,\s*", str(g)) if i in CRIME else [str(g)])
            if n and n != "Civilians" and not n.startswith(("Government of", "XXX"))]


def ucdp_actors(raw: bytes) -> dict[str, str]:
    """UCDP's actor list: the short name its events use → the full name in English (a renamed group: its latest,
    IS → Islamic State). The newest entry of a name wins; a full name that is the short one, or lost to the file's
    code page, is left out."""
    z = zipfile.ZipFile(io.BytesIO(raw))
    data = z.read(next(n for n in z.namelist() if n.endswith(".csv")))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")            # the 2026 file is Windows-1252
    out, seen = {}, {}
    for r in csv.DictReader(io.StringIO(text)):
        short, aid = (r.get("NameData") or "").strip(), int(r.get("ActorId") or 0)
        full = ((r.get("NewNameFullEng") or "").split(", ")[-1] if r.get("NameChange") == "1" else "") \
            or r.get("NameOrigFullEng") or r.get("NameOrigFull") or ""
        full = full.strip()
        if short and aid >= seen.get(short, -1):
            seen[short] = aid
            if full and full.lower() not in ("n/a", short.lower()) and "?" not in full:
                out[short] = full
            else:
                out.pop(short, None)
    return out


def _governments(text: str, unmatched: set) -> list[str]:
    """'Government of Russia (Soviet Union), Government of Iran' → ['RUS', 'IRN']; rebel groups are not states."""
    out = []
    for part in str(text or "").split(","):
        part = part.strip()
        if part.startswith("Government of "):
            iso = _iso(part.removeprefix("Government of "), unmatched)
            if iso:
                out.append(iso)
    return out


def ucdp_acd(raw: bytes) -> dict:
    """UCDP/PRIO armed conflicts active in the file's last year: sides, the states backing each, what they fight
    over, how hard (1 = 25-999 battle deaths a year, 2 = war, 1000+)."""
    z = zipfile.ZipFile(io.BytesIO(raw))
    df = pd.read_csv(io.BytesIO(z.read(next(n for n in z.namelist() if n.endswith(".csv")))))
    year = int(df["year"].max())
    unmatched: set = set()
    out = []
    for _, r in df[df["year"] == year].iterrows():
        where = []
        for loc in str(r["location"]).split(","):
            iso = _iso(loc.strip(), unmatched)
            if iso:
                where.append(iso)
        out.append({"id": int(r["conflict_id"]), "location": str(r["location"]),
                    "side_a": str(r["side_a"]), "side_b": str(r["side_b"]),
                    "a": _governments(r["side_a"], unmatched), "b": _governments(r["side_b"], unmatched),
                    "a_backers": _governments(r.get("side_a_2nd"), unmatched),
                    "b_backers": _governments(r.get("side_b_2nd"), unmatched),
                    "where": where, "over": INCOMPAT.get(int(r["incompatibility"]), "?"),
                    "territory": "" if pd.isna(r["territory_name"]) else str(r["territory_name"]),
                    "intensity": int(r["intensity_level"]), "type": CONFLICT_TYPE.get(int(r["type_of_conflict"]), "?"),
                    "since": str(r["start_date"])[:4]})
    return {"year": year, "conflicts": out, "unmatched": sorted(unmatched)}


# ── EU sanctions map ─────────────────────────────────────────────────────────

def _list(v):
    if isinstance(v, list):
        return v
    try:
        return ast.literal_eval(v) if isinstance(v, str) and v.startswith("[") else []
    except (ValueError, SyntaxError):
        return []


# OFAC program tags whose name is no country's, placed by OFAC's own tag definitions (sanctionslist.ofac.treas.gov
# "Program Tags"); a tag named after a country (IRAN-EO13902, LIBYA3, CAATSA - RUSSIA) is matched by that name —
# except the Ukraine-/Russia-related orders whose operative text targets Russia: EO 13661 (officials of the Russian
# government, its arms sector) and EO 13662 (sectors of the Russian economy), and the SSIDES act; EO 13660 (persons
# undermining Ukraine) and EO 13685 (the Crimea region) stay on Ukraine
OFAC_PLACE = {"DPRK": "PRK", "BURMA": "MMR", "CAR": "CAF", "DRCONGO": "COD", "DARFUR": "SDN", "HK": "HKG",
              "IFSR": "IRN", "IRGC": "IRN", "IFCA": "IRN", "HRIT-IR": "IRN", "HRIT-SY": "SYR", "PAARSSR": "SYR",
              "PEESA": "RUS", "MAGNIT": "RUS", "SSIDES": "RUS", "UKRAINE-EO13661": "RUS", "UKRAINE-EO13662": "RUS",
              "UHRPA": "CHN", "NS-PLC": "PSE"}
# programs about a kind of act, not a country: terrorism, narcotics, proliferation, cyber, rights abuse, …
OFAC_THEMATIC = {"SDGT", "SDNTK", "SDNT", "NPWMD", "ILLICIT", "GLOMAG", "TCO", "CYBER", "ELECTION", "FTO",
                 "HOSTAGES", "ICC", "BALKANS", "PAIPA", "NS", "FSE", "CAATSA", "SDT"}


def _ofac_place(tag: str, unmatched: set) -> str | None:
    t = tag.split(" - ", 1)[-1].strip()               # "CAATSA - RUSSIA" → RUSSIA
    base = re.sub(r"\d+$", "", t.split("-")[0]).strip()
    for k in (t, base):
        if k in OFAC_PLACE:
            return OFAC_PLACE[k]
    if base in OFAC_THEMATIC:
        return None
    iso = world.iso3(base.title())
    if iso is None:
        unmatched.add(tag)
    return iso


def ofac(raw: bytes) -> dict:
    """OFAC's SDN list (no header: ent_num, name, type, programs "A] [B", …) → per country the entries under each of
    its programs; the thematic ones apart; tags placed nowhere in `unmatched` (a new program shows there)."""
    unmatched: set = set()
    countries: dict[str, dict[str, int]] = {}
    thematic: dict[str, int] = {}
    entries = 0
    for row in csv.reader(io.StringIO(raw.decode("utf-8", "replace"))):
        if len(row) < 4 or not row[0].strip().isdigit():
            continue
        entries += 1
        for tag in {x.strip(" []") for x in row[3].split("] [")} - {"", "-0-"}:
            iso = _ofac_place(tag, unmatched)
            if iso:
                countries.setdefault(iso, {})
                countries[iso][tag] = countries[iso].get(tag, 0) + 1
            else:
                thematic[tag] = thematic.get(tag, 0) + 1
    return {"countries": countries, "thematic": thematic, "entries": entries, "unmatched": sorted(unmatched)}


def trade(raw: bytes) -> dict:
    """Comtrade's per-reporter flows → {iso: {year, x_total, m_total, x: {partner: % of its exports}, m: {…imports}}}.
    Partner "0" is the world (the total); Comtrade's own areas are no country: "_"-codes, its "nes" regions (a digit in
    the code: S19 "Other Asia, nes" — its note names no country, so none is assumed), free zones (X2), special
    categories (XX). Territories the map does not draw (Gibraltar, Bonaire, …) stay in `unmatched`."""
    d = json.loads(raw)
    ref, unmatched, out = d.get("partners") or {}, set(), {}
    for iso, r in (d.get("reporters") or {}).items():
        if not r.get("year") or world.countries().get(iso) is None:
            continue
        rec = {"year": r["year"]}
        for f, k in (("X", "x"), ("M", "m")):
            vals = r.get(f) or {}
            total = vals.get("0")
            rec[f"{k}_total"] = total
            shares = {}
            for code, v in vals.items():
                p = ref.get(code)
                if code == "0" or not total:
                    continue
                if p and world.countries().get(p) is not None:
                    shares[p] = shares.get(p, 0) + 100 * v / total
                elif p and not p.startswith("_") and not re.search(r"\d", p) and p.strip() not in ("XX", "X2", "X1", "R4"):
                    unmatched.add(p.strip())
            rec[k] = dict(sorted(shares.items(), key=lambda x: -x[1]))
        out[iso] = rec
    years = [r["year"] for r in out.values()]
    return {"reporters": out, "year": max(set(years), key=years.count) if years else None,
            "unmatched": sorted(unmatched)}


# "articles the product of X[, of Y][ and Z]" in a chapter 99 heading of the US tariff schedule
_ORIGIN = re.compile(r"[Pp]roducts? of (?:the )?((?:[A-Z][\w'’.-]*)(?:[ ,]+(?:[A-Z][\w'’.-]*|d['’`]Ivoire|of(?: a)?|and|or|the))*)")
_ADD = re.compile(r"(?:\+|plus)\s*(?:a duty of\s*)?(\d+(?:\.\d+)?)\s*%")
_FLAT = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*%\s*$")


def _origins(phrase: str, unmatched: set) -> list[str]:
    """ "China and Hong Kong", "France, of Germany, of Spain", "Bosnia and Herzegovina", "European Union" → ISO-3s
    (the EU: its members, blocs.py's own list). A name tried whole before it is split on commas, then on and/or."""
    def one(name: str) -> list[str] | None:
        name = re.sub(r"^(?:(?:and|or|of|the|a)\s+)+", "", name.strip(" ,"))
        if name == "European Union":
            return list(blocs.BLOCS["EU"][2])
        iso = world.iso3(name)
        return [iso] if iso else None

    phrase = re.sub(r"(?:[ ,]+(?:of(?: a)?|and|or|the))+$", "", re.sub(r"d[`’]Ivoire", "d'Ivoire", phrase))
    out = []
    for part in [phrase] if one(phrase) else re.split(r",\s*", phrase):
        hit = one(part)
        if hit is None:                     # "Côte d'Ivoire or Namibia", "China and Hong Kong"
            for bit in re.split(r"\s+(?:and|or)\s+", part):
                if bit.strip() and (h := one(bit)) is None:
                    unmatched.add(bit.strip())
                out += h or []
        else:
            out += hit
    return out


def us_tariffs(raw: bytes) -> dict:
    """The US tariff schedule's chapter 99 (subchapter 9903: trade remedies, Sections 232 / 301, the reciprocal and
    country-specific duties) → per country of origin its headings with a rate: `add` = % added to the normal duty
    ("+ 25%"), `flat` = a rate that replaces it ("15%"); a heading that adds nothing ("the duty provided in the
    applicable subheading", "No change") is left out. Only what the heading's own words name."""
    unmatched: set = set()
    countries: dict[str, list[dict]] = {}
    lines = 0
    for r in json.loads(raw):
        desc, gen = r.get("description") or "", (r.get("general") or "").strip()
        add, flat = _ADD.search(gen), _FLAT.match(gen)
        if not (add or flat):
            continue
        isos = {i for m in _ORIGIN.finditer(desc) for i in _origins(m.group(1).strip(" ,"), unmatched)}
        if not isos:
            continue
        lines += 1
        rec = {"h": r["htsno"], "add": float(add.group(1)) if add else None,
               "flat": float(flat.group(1)) if flat else None, "what": desc[:160]}
        for iso in isos:
            countries.setdefault(iso, []).append(rec)
    return {"countries": countries, "lines": lines, "unmatched": sorted(unmatched)}


def _wto_name(name: str) -> str | None:
    """A WTO member as its statistics write it ("Saudi Arabia, Kingdom of9", "Hong Kong, China", "European Union5")
    → ISO-3, or "EU" for the Union as one member."""
    name = re.sub(r"\s*\d+$", "", name).strip()
    if name.startswith("European Union"):
        return "EU"
    return world.iso3(name) or world.iso3(re.sub(r",\s*(?:the\s+)?[^,]*$", "", name))


def wto_measures(raw: bytes) -> dict:
    """The WTO's "Reporting Member vs Exporter" table of definitive anti-dumping or countervailing measures: how many
    each member has imposed on each exporter's goods since 1995 (imposed, not in force). {"period", "by": {member:
    {exporter: n}}, "joint": members whose counts are a customs union's joint measures (marked *), "unmatched"}."""
    rows = next(iter(xlsx(raw).values()))
    period = re.search(r"(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4})", rows[0].get("A", ""))
    head = next(i for i, r in enumerate(rows) if r.get("A", "").strip() == "Exporter")
    unmatched: set = set()
    cols = {}
    for col, name in rows[head].items():
        if col != "A" and name.strip() != "Total":
            if (iso := _wto_name(name)):
                cols[col] = iso
            else:
                unmatched.add(name.strip())
    by: dict[str, dict[str, int]] = {}
    joint: set = set()
    for r in rows[head + 1:]:
        name = r.get("A", "").strip()
        if name == "Total":
            break
        exp = _wto_name(name)
        if not exp:
            unmatched.add(name) if name else None
            continue
        for col, v in r.items():
            if col in cols and (m := re.match(r"(\d+)(\*?)", v.strip())):
                by.setdefault(cols[col], {})[exp] = by.get(cols[col], {}).get(exp, 0) + int(m.group(1))
                if m.group(2):
                    joint.add(cols[col])
    iso_day = lambda d: f"{d[6:]}-{d[3:5]}-{d[:2]}"
    return {"period": [iso_day(period.group(1)), iso_day(period.group(2))] if period else None, "by": by,
            "joint": sorted(joint), "unmatched": sorted(unmatched)}


_MONTH_DAY = re.compile(r"(January|February|March|April|May|June|July|August|September|October|November|December)"
                        r"\s+(\d{1,2}),\s+(\d{4})")


def us_retaliation(raw: bytes) -> dict:
    """The US Commerce Department's Foreign Retaliations timeline: per US action (its section titles), each partner's
    retaliatory tariffs — rates, the date they took effect and the page's own note (suspended, reduced, removed).
    "The European Union" → its members (blocs.py's list), each measure once per member."""
    import html as _html
    text = raw.decode("utf-8", "replace")
    body = text[text.find("<main"):text.find("</main>")] if "<main" in text else text
    clean = lambda c: _html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c))).replace("\xa0", " ").strip()
    unmatched: set = set()
    rows: list[tuple[dict, list]] = []                       # (measure, its partners), expanded at the end
    parts = re.split(r"<h2[^>]*>(.*?)</h2>", body, flags=re.S)
    for title, chunk in zip(parts[1::2], parts[2::2]):
        action = clean(title).removesuffix(" Retaliations")
        for table in re.findall(r"<table.*?</table>", chunk, re.S):
            who, group = None, []
            for tr in re.findall(r"<tr.*?</tr>", table, re.S):
                cells = [clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                if not cells:
                    continue
                if len(cells) == 5:                          # a partner's first row; the next rows continue it
                    name = re.sub(r"^The\s+", "", cells[0])
                    who = list(blocs.BLOCS["EU"][2]) if name == "European Union" else [world.iso3(name)]
                    if who == [None]:
                        unmatched.add(name)
                        who = None
                    group = []
                if who is None or len(cells) < 2:
                    continue
                rates, when = cells[-2], cells[-1]
                day = _MONTH_DAY.match(when)                 # the cell opens with the date it took effect, or is prose
                note = when.split("*", 1)[1].strip(" *") if "*" in when else ("" if day else when)
                rec = {"action": action, "rates": re.sub(r"\s*[Tt]ariffs\b", "", rates).strip() or None,
                       "since": (f"{day.group(3)}-{datetime.strptime(day.group(1), '%B').month:02d}-"
                                 f"{int(day.group(2)):02d}") if day else None, "note": note or None}
                group.append(rec)
                if note:                                     # a footnote under a group's last row covers the group
                    for g in group:
                        g["note"] = g["note"] or note
                rows.append((rec, who))
    measures = [{**rec, "iso": iso} for rec, who in rows for iso in who]
    for m in measures:                                       # the page's words decide the state, never a guess
        n = (m["note"] or "").lower()
        part = "all but" in n or "certain" in n
        m["state"] = (("PARTLY " if part else "") + "SUSPENDED" if "suspen" in n else
                      ("PARTLY " if part else "") + "REMOVED" if "removed" in n else "REDUCED" if "reduced" in n
                      else "IN FORCE")
    return {"measures": measures, "unmatched": sorted(unmatched)}


def eu_sanctions(raw: bytes) -> dict:
    """Regimes in force in the EU (its own and the UN's it applies) → per country, plus the thematic ones."""
    unmatched: set = set()
    countries: dict[str, list] = {}
    thematic = []
    for r in json.loads(raw).get("data", []):
        c = (r.get("country") or {}).get("data")
        by = ((r.get("adopted_by") or {}).get("data") or {}).get("title")
        measures = sorted({((m.get("type") or {}).get("data") or {}).get("title") for m in
                           (r.get("measures") or {}).get("data", [])} - {None})
        reg = {"id": int(r["id"]), "name": str(r.get("specification") or "").strip(), "by": by,
               "measures": measures}
        if isinstance(c, dict) and c.get("code"):
            iso = _iso(c["code"], unmatched)
            if iso:
                countries.setdefault(iso, []).append(reg)
            else:
                unmatched.add(f"{c.get('code')} {c.get('title')}")
        else:
            thematic.append(reg)
    stamps = [int(r["amendment"]) for r in json.loads(raw).get("data", []) if str(r.get("amendment") or "").isdigit()]
    last = datetime.fromtimestamp(max(stamps), timezone.utc).date().isoformat() if stamps else None
    return {"countries": countries, "thematic": thematic, "unmatched": sorted(unmatched), "last": last}


# ── Geopolitical Risk index ──────────────────────────────────────────────────

def _xls(raw: bytes, date_col: str | None = None) -> pd.DataFrame:
    """The first sheet of an .xls (the GPR files are BIFF, xlrd's format) as a frame; `date_col` from Excel days."""
    book = xlrd.open_workbook(file_contents=raw)
    sh = book.sheet_by_index(0)
    head = [str(c) for c in sh.row_values(0)]
    df = pd.DataFrame([sh.row_values(i) for i in range(1, sh.nrows)], columns=head).replace("", np.nan)
    if date_col:
        df[date_col] = [xlrd.xldate_as_datetime(v, book.datemode) if isinstance(v, float) and not np.isnan(v) else pd.NaT
                        for v in df[date_col]]
    return df


def gpr_frame(raw: bytes) -> pd.DataFrame:
    """The whole monthly GPR sheet: DatetimeIndex (month start), every column as read, sorted, no-month rows dropped."""
    df = _xls(raw, "month")
    df["month"] = pd.to_datetime(df["month"], errors="coerce")
    return df.dropna(subset=["month"]).set_index("month").sort_index()


def gpr(raw: bytes, years: int = 10) -> dict:
    """Monthly: the world (GPR, threats GPRT, acts GPRA) and each country's GPRC_<ISO3>; the last `years` kept
    for the charts, the whole history for each line's place in it (`pct`: share of months at or below now)."""
    df = gpr_frame(raw)
    cut = df.index.max() - pd.DateOffset(years=years)
    lines = {"WORLD": "GPR", "THREATS": "GPRT", "ACTS": "GPRA",
             **{c.removeprefix("GPRC_"): c for c in df.columns if str(c).startswith("GPRC_")}}
    out = {}
    for key, col in lines.items():
        s = pd.to_numeric(df[col], errors="coerce").dropna()
        if s.empty:
            continue
        now = float(s.iloc[-1])
        out[key] = {"now": now, "month": s.index[-1].date().isoformat(), "avg12": float(s.iloc[-13:-1].mean()),
                    "pct": float((s <= now).mean() * 100),
                    "series": [[d.date().isoformat(), round(float(v), 2)] for d, v in s[s.index > cut].items()]}
    return out


def tpu(raw: bytes, years: int = 10) -> dict:
    """The Trade Policy Uncertainty index, monthly (sheet TPU_MONTHLY, column TPU), in gpr()'s shape for one line."""
    rows = xlsx(raw)["TPU_MONTHLY"]
    col = {v: k for k, v in rows[0].items()}["TPU"]
    s = pd.Series({pd.Timestamp("1899-12-30") + pd.Timedelta(days=int(float(r["A"]))): float(r[col])
                   for r in rows[1:] if r.get("A") and r.get(col)}).sort_index()
    now, cut = float(s.iloc[-1]), s.index[-1] - pd.DateOffset(years=years)
    return {"now": now, "month": s.index[-1].date().isoformat(), "avg12": float(s.iloc[-13:-1].mean()),
            "pct": float((s <= now).mean() * 100),
            "series": [[d.date().isoformat(), round(v, 2)] for d, v in s[s.index > cut].items()]}


def supply(raw: bytes) -> dict:
    """Per good: each reporter's share of the exports and of the imports all reporters declare (%, 2 dp), largest
    first, with the totals (US$) and how many reporters answered."""
    d = json.loads(raw)
    goods = {}
    for hs, g in d.get("goods", {}).items():
        out = {"label": g["label"], "partial": g.get("partial", False)}
        for f in ("X", "M"):
            tot = sum(g[f].values())
            out[f.lower()] = [[iso, round(v / tot * 100, 2)] for iso, v in sorted(g[f].items(), key=lambda x: -x[1])] \
                if tot else []
            out[f.lower() + "_total"] = tot
        out["n"] = len(g["X"])
        goods[hs] = out
    return {"year": d.get("year"), "goods": goods, "unmatched": []}


def gpr_daily(raw: bytes, days: int = 730) -> dict:
    df = _xls(raw)
    df["day"] = pd.to_datetime(pd.to_numeric(df["DAY"], errors="coerce").astype("Int64").astype(str), format="%Y%m%d",
                               errors="coerce")
    df = df.dropna(subset=["day"]).sort_values("day").tail(days)
    return {"x": [d.date().isoformat() for d in df["day"]],
            "gprd": [None if pd.isna(v) else round(float(v), 2) for v in df["GPRD"]],
            "ma30": [None if pd.isna(v) else round(float(v), 2) for v in df["GPRD_MA30"]]}


# ── Wikipedia: overseas military bases ──────────────────────────────────────

_REF = re.compile(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", re.S)
_LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]")
_BASE = re.compile(r"\b(?:bases?|camp|station|barracks|garrison|facility|forces?|airfield|air ?base|naval)\b", re.I)
_HOST = re.compile(r"\{\{\s*(?:[Ff]lag\w*\s*\|\s*([^}|]+?)\s*(?:\|[^}]*)?|([A-Z]{3}))\s*\}\}")


def wiki_links(text: str) -> list[str]:
    """The articles a wikitext links (no files or categories, no anchors), references left out."""
    return [m.group(1).strip() for m in _LINK.finditer(_REF.sub("", text))
            if not re.match(r"(?i)(file|image|category|wikt?|wiktionary):", m.group(1).strip())]


def _plain(text: str) -> str:
    t = _LINK.sub(lambda m: m.group(2) or m.group(1), text)
    t = re.sub(r"\{\{[^{}]*\}\}", "", t)
    t = re.sub(r"'{2,}|<[^>]+>", "", t)
    return re.sub(r"\s+", " ", t.replace("||", " · ").replace("|", " ")).strip(" ·")


ZONES_SKIP = ("russian_",)               # Ukraine: DeepStateMap's daily line


def atlynx_zone_names(js: str) -> list[str]:
    """The zone archives the Atlynx map's own config names (`polygon: customBordersUrl("mexico_nov2026")`), as dated
    as its last update — so a renamed file is found; its border-line archives left out."""
    names = re.findall(r'polygon:\([\w,.]*customBordersUrl\)\("([\w.-]+)"\)', js)
    return [n for n in dict.fromkeys(names) if not n.startswith(ZONES_SKIP)]


def atlynx_energy_month(js: str) -> str | None:
    """The month of the energy layer the Atlynx config reads (`let n="2026-10",o=…energy/energy_lines_${n}`)."""
    m = re.search(r'"(\d{4}-\d{2})"[^;]{0,80}energy/energy_lines_', js)
    return m.group(1) if m else None


PIPE_KEYS = ("n", "f", "s", "fr", "to", "cap", "cu", "km", "sy", "ow")


def atlynx_energy(lines: dict, lng: dict, oil: dict) -> dict:
    """The energy layer's facts: per pipeline its name, fuel (o oil, g gas, n NGL), status, the countries it crosses,
    from → to, capacity in its unit, km, start year, owners; per LNG terminal name, export/import, status, country,
    capacity (Mt a year), owners; per oil export terminal name, country, status, who holds it. Notes and their
    sources' words are left out."""
    codes = lambda v: re.findall(r"\b[A-Z]{3}\b", v) if isinstance(v, str) else [c for c in v or [] if isinstance(c, str)]
    pipes = {k: {**{x: v[x] for x in PIPE_KEYS if v.get(x) not in (None, "", "nan")}, "cc": codes(v.get("cc"))}
             for k, v in lines.items() if isinstance(v, dict)}
    pt = lambda f: [round(c, 3) for c in (f.get("geometry") or {}).get("coordinates", [])[:2]]
    terminals = [{"n": p.get("n"), "t": p.get("t"), "s": p.get("s"), "cc": p.get("cc"), "mt": p.get("mt"), "ow": p.get("ow"),
                  "at": pt(f)} for f in lng.get("features", []) for p in [f.get("properties") or {}] if len(pt(f)) == 2]
    oils = [{"n": p.get("name"), "c": p.get("country"), "s": p.get("status"), "h": p.get("h"), "at": pt(f)}
            for f in oil.get("features", []) for p in [f.get("properties") or {}] if len(pt(f)) == 2]
    return {"pipes": pipes, "lng": terminals, "oil": oils}


def atlynx_dispute_names(js: str) -> list[str]:
    """The dispute archives the Atlynx config reads, as paths from its tiles' root: `r2Url("world_disputes_v3.pmtiles")`
    at the root, `customBordersUrl("ethiopia_eritrea_disputes_…")` under Custom Borders (its file list keeps old names)."""
    found = re.findall(r'(r2Url|customBordersUrl)\)\("([\w.-]*disputes[\w.-]*?)(?:\.pmtiles)?"\)', js)
    return list(dict.fromkeys(n if fn == "r2Url" else "Custom Borders/" + n for fn, n in found))


def atlynx_js(js: str) -> list[dict]:
    """The bases list in the Atlynx de facto map's script → facts only: name, who runs it (`op`), its partners, the
    host it names, where it is, opened, troops, function, status, former. Their written descriptions are left out."""
    out = []
    for m in re.finditer(r'\{name:"((?:[^"\\]|\\.)*)",nation:"([A-Z0-9_]+)"', js):
        seg = js[m.end():js.find("}", m.end())]
        def f(k, pat=r'"((?:[^"\\]|\\.)*)"'):
            x = re.search(rf"[,{{]{k}:{pat}", seg)
            return json.loads(f'"{x.group(1)}"') if x and pat.startswith('"') else (x.group(1) if x else None)
        lat, lon = f("lat", r"(-?[\d.]+)"), f("lon", r"(-?[\d.]+)")
        if lat is None or lon is None:
            continue
        pn = re.search(r"participatingNations:\[([^\]]*)\]", seg)
        out.append({"name": json.loads(f'"{m.group(1)}"'), "op": m.group(2), "host": f("territory"),
                    "lat": float(lat), "lon": float(lon), "partners": re.findall(r'"([A-Z0-9_]+)"', pn.group(1)) if pn else [],
                    "opened": f("opened", r"(\d+)"), "soldiers": f("soldiers"), "fn": f("fn"), "status": f("status"),
                    "former": bool(re.search(r"[,{]former:(?:!0|true)", seg))})
    return out


REACH_KEY = re.compile(r"Influence|Prox|Partner")      # an Atlynx colour that paints a state's reach beyond its ground
_OPS = {"get", "in", "literal", "all", "any", "case", "match", "has", "to-string", "coalesce", "id"}


def atlynx_reach(js: str) -> dict:
    """The Atlynx de facto map's scripts → who a state reaches beyond its ground, as its map paints it: `inf` [[state,
    kind, [codes]]] — a legend colour of the state's (UAE Influence, Iranian Proxies …) over the country and zone codes of
    the layers filled with it (its zone codes are those of the Atlynx zones' MapTint_3), and China's two lists —; `ties`
    [[a, b, kind]] (pairs of sides: allied, reported); `sites` = the Iran-backed militias' sites in Iraq (its MILITIA_SITES:
    lon, lat, kind, precision, groups, name, last reported) and `groups` {id: [short, name, tier]}. Facts only: their
    descriptions, places and events are never kept. Pure."""
    hexes = dict(re.findall(r'\b([a-z][A-Za-z0-9]*):"(#[0-9A-Fa-f]{6})"', js))
    owner = {}                                  # a colour of a state's legend (not its own first row) → the state
    for st, rows in re.findall(r'\b([A-Z]{3}):\{base:\[((?:\{color:"#[0-9A-Fa-f]{6}",label:"[^"]*"\},?)+)\]', js):
        for c in re.findall(r'color:"(#[0-9A-Fa-f]{6})"', rows)[1:]:
            owner.setdefault(c.upper(), st)
    inf: dict[tuple, set] = {}
    for chunk in js.split('id:"')[1:]:          # one layer: its id to the next
        m = re.search(r'"fill-color":(?:\w+\.)?COLORS\.(\w+)', chunk)
        f = re.search(r"filter:(.*?),paint:", chunk)
        if not (m and f and REACH_KEY.search(m.group(1)) and (st := owner.get(hexes.get(m.group(1), "").upper()))):
            continue
        kind = re.sub(r"(?<!^)([A-Z])", r" \1", re.sub(r"^[a-z]+", "", m.group(1))).lower()   # uaeMinorInfluence → minor influence
        codes = {c for c in re.findall(r'"([A-Z]{3})"', f.group(1))} | {c.upper() for c in re.findall(r'\w\("([a-z]{3})"', f.group(1))}
        inf.setdefault((st, kind), set()).update(codes - {st})
    for kind, k in (("influence", "INFLUENCE"), ("treaty ally", "TREATY_ALLY")):
        if (m := re.search(rf'"CHINA_{k}_STATES",0,\[([^\]]*)\]', js)):
            inf.setdefault(("CHN", kind), set()).update(re.findall(r'"([A-Z]{3})"', m.group(1)))
    q = r'"((?:[^"\\]|\\.)*)"'
    sites = [[float(x), float(y), kind, prec, re.findall(r'group:"(\w+)"', g), json.loads(f'"{name}"'), last]
             for name, x, y, kind, prec, g, last in re.findall(
                 rf'\{{id:"[\w-]+",name:{q},place:"(?:[^"\\]|\\.)*",at:\[(-?[\d.]+),(-?[\d.]+)\],kind:"(\w+)",precision:"(\w+)",'
                 r'groups:\[(.*?)\],lastReported:"([\d-]+)"', js)]
    return {"inf": [[st, kind, sorted(c)] for (st, kind), c in sorted(inf.items()) if c],
            "ties": [[a, b, k] for a, b, k in re.findall(r'\{id:"[\w-]+",a:"([A-Z]{3})",b:"([A-Z]{3})",kind:"([a-z]+)"', js)],
            # Atlynx's Iran–Iraq panel ("Iran's armed reach in Iraq"): every site is in Iraq, every group Iran-backed
            "sites": {"by": "IRN", "in": "IRQ", "rows": sites},
            "groups": {i: [sh, json.loads(f'"{n}"'), int(t)] for i, sh, n, t in
                       re.findall(rf'\{{id:"(\w+)",short:"([^"]+)",name:{q},tier:(\d)', js)}}


def bases(raw: bytes) -> dict:
    """Wikipedia's list of countries with overseas military bases → {asof, rev, bases: [{op, host, name, lon, lat,
    note}]}: per operator (its section) and host (the row's flag), every place the row links that has coordinates of
    its own (the base's article, else its town's); the caller keeps those inside the host. Pure."""
    from monitor.geo import world
    j = json.loads(raw)
    text, coords = _REF.sub("", j.get("text") or ""), j.get("coords") or {}
    out, op = [], None
    for part in re.split(r"^(==[^=].*?==)\s*$", text, flags=re.M):
        if re.match(r"^==[^=].*==$", part):
            op = world.iso3(part.strip("= "))
            continue
        if op is None:
            continue
        for row in re.split(r"\n\|-", part):
            host = next((h for m in _HOST.finditer(row) if (h := world.iso3(m.group(1) or m.group(2)))), None)
            if host is None or host == op:
                continue
            cells = [_plain(c) for c in re.split(r"\n[|!]|\|\|", row)]
            cells = [c for c in cells if c and not re.fullmatch(r"\W*", c)]
            last = cells[-1] if cells else ""     # the details, else a head count ("Est. 1,500")
            staff = last if len(last) <= 40 and re.search(r"\d", last) else None
            found, cut = [], re.split(r"\n[|!]|\|\|", row)
            filled = [i for i, c in enumerate(cut) if (p := _plain(c)) and not re.fullmatch(r"\W*", p)]
            tail = (filled[:-1] if staff else filled)[-1:] or [-1]                  # the details cell
            tail = tail[0]
            for i, cell in enumerate(cut):
                plain = _plain(cell)
                note = (plain if staff or plain == last else last)[:160]
                for m in _LINK.finditer(cell):
                    t = m.group(1).strip()
                    found.append((i, t, (m.group(2) or t).strip(), coords.get(t) or coords.get(t[:1].upper() + t[1:]), note))
            # a row often names the base's town, then the base's own article: a town cell gives way to a details link
            # that reads as a base (its place when the article has coordinates, else its name at the town's spot)
            # (a proper name — "listening post" is no base's article; a details link the town cells also name means
            # those cells list bases, not towns)
            towns = {t for i, t, *_ in found if i < tail}
            own = [(name, c) for i, t, name, c, _ in found if i == tail and _BASE.search(t) and name[:1].isupper()]
            own = [] if any(t in towns for i, t, *_ in found if i == tail) else own
            for i, t, name, c, note in found:
                town = i < tail and own and not _BASE.search(t)
                if not c or (town and any(oc for _, oc in own)):
                    continue
                out.append({"op": op, "host": host, "name": own[0][0] if town else name, "lon": c[0], "lat": c[1],
                            "note": note, "staff": staff})
    return {"asof": (j.get("ts") or "")[:10] or None, "rev": j.get("rev"), "bases": out}


# ── IMF PortWatch ────────────────────────────────────────────────────────────

def chokepoints(points_raw: bytes, transits_raw: bytes | None) -> dict:
    """Each chokepoint: where, what passes (industries), ships a day over the last 7 days, the same 7 days a
    year before, and weekly totals for its spark."""
    pts = json.loads(points_raw)
    tr = pd.DataFrame(json.loads(transits_raw)) if transits_raw else pd.DataFrame()
    last = None
    if not tr.empty:
        tr["day"] = pd.to_datetime(tr["date"], errors="coerce", unit="ms" if tr["date"].dtype != object else None)
        tr = tr.dropna(subset=["day"])
        last = tr["day"].max()
    out = []
    for p in pts:
        row = {"id": p["portid"], "name": p["portname"], "lon": p["lon"], "lat": p["lat"],
               "year_total": p.get("vessel_count_total"), "tanker_share": None,
               "goods": [x for x in (p.get("industry_top1"), p.get("industry_top2"), p.get("industry_top3")) if x],
               "day7": None, "day7_ago": None, "chg": None, "weekly": []}
        if p.get("vessel_count_total"):
            row["tanker_share"] = round(100 * (p.get("vessel_count_tanker") or 0) / p["vessel_count_total"], 1)
        if last is not None:
            g = tr[tr["portid"] == p["portid"]].set_index("day")["n_total"].astype(float)
            now7 = g[g.index > last - pd.Timedelta(days=7)]
            ago7 = g[(g.index > last - pd.Timedelta(days=371)) & (g.index <= last - pd.Timedelta(days=364))]
            if len(now7):
                row["day7"] = round(float(now7.mean()), 1)
            if len(ago7):
                row["day7_ago"] = round(float(ago7.mean()), 1)
            if row["day7"] is not None and row["day7_ago"]:
                row["chg"] = round((row["day7"] / row["day7_ago"] - 1) * 100, 1)
            wk = g.resample("W").sum()
            row["weekly"] = [int(v) for v in wk.iloc[-52:]]
        out.append(row)
    return {"last": last.date().isoformat() if last is not None else None, "chokepoints": out}


# ── FRED ─────────────────────────────────────────────────────────────────────

def fred(raw: bytes, labels: dict[str, str]) -> dict:
    """Each series: last value and day, the value a month and a year before it, weekly closes for 2 years."""
    texts = json.loads(raw)
    out = {}
    for sid, label in labels.items():
        if sid not in texts:
            continue
        f = pd.read_csv(io.StringIO(texts[sid]))
        s = pd.Series(pd.to_numeric(f[sid], errors="coerce").values,
                      index=pd.to_datetime(f.iloc[:, 0], errors="coerce")).dropna().sort_index()
        if s.empty:
            continue
        t = s.index[-1]

        def at(back):
            b = s[s.index <= t - back]
            return float(b.iloc[-1]) if len(b) else None
        wk = s[s.index > t - pd.DateOffset(years=2)].resample("W").last().dropna()
        out[sid] = {"label": label, "last": float(s.iloc[-1]), "day": t.date().isoformat(),
                    "m1": at(pd.DateOffset(months=1)), "y1": at(pd.DateOffset(years=1)),
                    "weekly": [round(float(v), 4) for v in wk]}
    return out


# ── World Mining Data (minerals) ─────────────────────────────────────────────

_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def xlsx(raw: bytes) -> dict[str, list[dict[str, str]]]:
    """{sheet: [{column letter: text}]} — an .xlsx is a zip of XML: read with the standard library."""
    import xml.etree.ElementTree as ET
    z = zipfile.ZipFile(io.BytesIO(raw))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = ["".join(t.text or "" for t in si.iter(f"{_X}t"))
                  for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(f"{_X}si")]
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    out = {}
    for s in ET.fromstring(z.read("xl/workbook.xml")).find(f"{_X}sheets"):
        target = rels[s.get(f"{_R}id")].lstrip("/").removeprefix("xl/")
        rows = []
        for row in ET.fromstring(z.read(f"xl/{target}")).iter(f"{_X}row"):
            r = {}
            for c in row.findall(f"{_X}c"):
                v = c.find(f"{_X}v")
                if v is not None and v.text is not None:
                    col = "".join(ch for ch in c.get("r", "") if ch.isalpha())
                    r[col] = shared[int(v.text)] if c.get("t") == "s" else v.text
            rows.append(r)
        out[s.get("name").strip()] = rows
    return out


def minerals(raw: bytes) -> dict:
    """World Mining Data table 6.4: per mineral its latest year's world total and every producer's share of it.
    {"year", "minerals": {name: {unit, year, total, by: {iso: [tonnes, share %, flag]}}}, "unmatched"}"""
    unmatched: set = set()
    out, years = {}, set()
    for name, rows in xlsx(raw).items():
        head = next((r for r in rows if r.get("A") == "Country"), None)
        total = next((r for r in rows if r.get("A") == "Total"), None)
        if not head or not total:
            continue
        cols = [c for c in sorted(head) if (head[c] or "").isdigit()]
        col = next((c for c in reversed(cols) if _num(total.get(c))), None)
        if col is None:
            continue
        tot = _num(total[col])
        by = {}
        for r in rows:
            if r is head or r is total or not r.get("A") or (v := _num(r.get(col))) is None or v <= 0:
                continue
            iso = _iso(r["A"], unmatched)
            if iso:
                prev = by.get(iso, [0, 0, ""])
                by[iso] = [prev[0] + v, round(100 * (prev[0] + v) / tot, 2), r.get("H", "")]
        years.add(int(head[col]))
        out[name] = {"unit": total.get("B", ""), "year": int(head[col]), "total": tot,
                     "by": dict(sorted(by.items(), key=lambda kv: -kv[1][0]))}
    return {"year": max(years, default=None), "minerals": out, "unmatched": sorted(unmatched)}


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


SEA_SKIP = {"northwest"}               # the Arctic passages: ice most of the year (SeaRoute leaves them out by default)
PASSAGES = {"babalmandab": "BAB-EL-MANDEB", "bering": "BERING STRAIT", "bosporus": "BOSPORUS", "chili": "CAPE HORN",
            "dardanelles": "DARDANELLES", "don-volga": "VOLGA-DON CANAL", "gibraltar": "GIBRALTAR", "malacca": "MALACCA",
            "ormuz": "HORMUZ", "panama": "PANAMA CANAL", "south_africa": "CAPE OF GOOD HOPE", "suez": "SUEZ CANAL",
            "sunda": "SUNDA STRAIT"}


def km(a, b) -> float:
    """Great-circle km between two [lon, lat]."""
    r = math.pi / 180
    h = math.sin((b[1] - a[1]) * r / 2) ** 2 + math.cos(a[1] * r) * math.cos(b[1] * r) * math.sin((b[0] - a[0]) * r / 2) ** 2
    return 12742 * math.asin(min(1.0, math.sqrt(h)))


def sea(raw: bytes) -> dict:
    """SeaRoute's lanes as a graph: nodes [[lon, lat]] (the lanes' ends, one across the antimeridian), edges
    [[a, b, km, passage index or -1, [[lon, lat] …] from a to b, simplified]] and the passages' names. Pure."""
    nodes, at, edges, names = [], {}, [], []

    def node(c) -> int:
        k = (round((c[0] + 180) % 360 - 180, 3), round(c[1], 3))
        if k not in at:
            at[k] = len(nodes)
            nodes.append(list(k))
        return at[k]

    for f in json.loads(raw)["features"]:
        g, ps = f["geometry"], (f.get("properties") or {}).get("passage")
        if ps in SEA_SKIP:
            continue
        for line in g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]:
            a, b = node(line[0]), node(line[-1])
            if a == b:
                continue
            if ps and ps not in names:
                names.append(ps)
            edges.append([a, b, round(sum(km(p, q) for p, q in zip(line, line[1:]))), names.index(ps) if ps else -1,
                          shapely.get_coordinates(shapely.simplify(shapely.linestrings(line), 0.005)).round(3).tolist()])
    return {"nodes": nodes, "edges": edges, "passages": [PASSAGES.get(n, n.upper()) for n in names]}


# SIEVCAC's armed groups (its own descriptions) → the map's names; the state's forces and unattributed cases: none
SIEVCAC_GROUPS = {"DISIDENCIA FARC": "FARC dissidents", "ELN": "ELN", "DISIDENCIA EPL": "EPL dissidents",
                  "URABEÑOS/AUTODEFENSAS GAITANISTAS DE COLOMBIA/ÁGUILAS NEGRAS/CLAN ÚSUGA": "Clan del Golfo",
                  "OTRA DISIDENCIA": "other FARC dissidents"}


def sievcac(raw: bytes) -> dict:
    """SIEVCAC's cases → {asof, latest "YYYY-MM", cases [[year, month, lon, lat, group]]}: one per armed group a case
    names (a combat names up to three), placed at its point. Pure."""
    d, out = json.loads(raw), []
    for rows in d.get("tables", {}).values():
        for r in rows:
            pt = next((v["coordinates"] for v in r.values() if isinstance(v, dict) and v.get("type") == "Point"), None)
            if not pt or not r.get("a_o") or not r.get("mes"):
                continue
            groups = {SIEVCAC_GROUPS[v] for k, v in r.items() if k.startswith(("descripci_n_grupo_armado",
                                                                                  "descripci_n_presunto")) and v in SIEVCAC_GROUPS}
            out += [[int(r["a_o"]), int(r["mes"]), round(pt[0], 4), round(pt[1], 4), g] for g in sorted(groups)]
    asof = datetime.fromtimestamp(d["updated"], timezone.utc).date() if d.get("updated") else None
    if asof:                                     # a case dated after the data's own update is a slip (one, 2026)
        out = [c for c in out if (c[0], c[1]) <= (asof.year, asof.month)]
    latest = max(((c[0], c[1]) for c in out), default=None)
    return {"asof": asof.isoformat() if asof else None,
            "latest": f"{latest[0]}-{latest[1]:02d}" if latest else None, "cases": out}


FOSSIL = {"Coal", "Gas", "Oil", "Petcoke"}
PLANT_MW = 300                        # the map's plants: this big, or nuclear (the country totals count every one)


def plants(raw: bytes) -> dict:
    """WRI's power plants → {fuels, plants [[lon, lat, fuel index, MW, name, iso]] (≥ PLANT_MW or nuclear, largest
    first), by {iso: {fuel: MW}} over every plant}. Pure."""
    fuels, out, by = [], [], {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        try:
            mw, lon, lat = float(r["capacity_mw"]), float(r["longitude"]), float(r["latitude"])
        except (KeyError, ValueError):
            continue
        f, iso = r.get("primary_fuel") or "Other", r.get("country") or ""
        by.setdefault(iso, {})[f] = by.get(iso, {}).get(f, 0) + mw
        if mw >= PLANT_MW or f == "Nuclear":
            if f not in fuels:
                fuels.append(f)
            out.append([round(lon, 3), round(lat, 3), fuels.index(f), round(mw), r.get("name") or "", iso])
    return {"fuels": fuels, "plants": sorted(out, key=lambda x: -x[3]),
            "by": {iso: {f: round(v) for f, v in sorted(m.items(), key=lambda kv: -kv[1])} for iso, m in by.items()}}


SHIP_TYPES = ("container", "dry_bulk", "general_cargo", "RoRo", "tanker")


def ports(raw: bytes) -> dict:
    """PortWatch's ports → {types, ports [[lon, lat, vessels, name, iso, main type index, % of its country's sea
    imports, % of exports, top industries]]}, busiest first. Pure."""
    out = []
    for a in json.loads(raw):
        n = a.get("vessel_count_total") or 0
        if a.get("lon") is None or a.get("lat") is None or n <= 0:
            continue
        kinds = [a.get(f"vessel_count_{t}") or 0 for t in SHIP_TYPES]
        out.append([round(a["lon"], 3), round(a["lat"], 3), n, a.get("portname") or "", a.get("ISO3") or "",
                    kinds.index(max(kinds)), round(a.get("share_country_maritime_import") or 0, 1),
                    round(a.get("share_country_maritime_export") or 0, 1),
                    " · ".join(x for x in (a.get("industry_top1"), a.get("industry_top2")) if x)])
    return {"types": [t.replace("_", " ").upper() for t in SHIP_TYPES], "ports": sorted(out, key=lambda x: -x[2])}


def density(raw: bytes) -> dict:
    """The density tiles → {origin [lon, lat] of the top-left corner, res (° a cell), grid (rows × cols, NaN where
    none)}. Pure."""
    d = json.loads(raw)
    n, keys = d["size"], [tuple(map(int, k.split(","))) for k in d["tiles"]]
    if not keys:
        return {}
    grid = np.full(((max(r for r, _ in keys) + 1) * n, (max(c for _, c in keys) + 1) * n), np.nan, np.float32)
    for (r, c), k in zip(keys, d["tiles"]):
        a = lerc.decode(base64.b64decode(d["tiles"][k]))
        grid[r * n:(r + 1) * n, c * n:(c + 1) * n] = a.filled(np.nan)
    return {"origin": d["origin"], "res": d["res"], "grid": grid}


# baselines (where a sea is measured from), a lone 12 NM line and joint regimes (a shared fishing or resource zone's
# outline: the Faroe–UK special area drew doubled lines, Iceland–Jan Mayen a box). Connection lines stay: they join a
# treaty to a median line (without them Malta's borders had seven loose ends)
EEZ_SKIP = ("baseline", "12 NM", "Joint regime")


def eez(raw: bytes) -> list[dict]:
    """Marine Regions' boundary lines → [{k, a, b, geometry}]: k = "o" a 200 NM limit (open sea beyond), "d" unsettled
    (a dispute), "s" any other (treaty, court ruling, median, joint regime, connection); a, b = the two sovereigns."""
    out = []
    for f in json.loads(raw).get("features") or []:
        p, g = f.get("properties") or {}, f.get("geometry")
        t = p.get("line_type") or ""
        if not g or any(x in t for x in EEZ_SKIP):
            continue
        k = "o" if t == "200 NM" else "d" if t.startswith("Unsettled") else "s"
        out.append({"k": k, "t": t, "a": p.get("sovereign1"), "b": p.get("sovereign2"), "geometry": g})
    return out
