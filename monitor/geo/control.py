"""De facto control inside a country, drawn here from town-level marks.

Source: Wikipedia's conflict "detailed map" modules (CC BY-SA 4.0, Wikipedia contributors) — every town a mark at
its coordinates, its file name saying who holds it (the module's own legend names each), every edit dated. Drawn
here, never traced, on the country's official districts (geoBoundaries, sources.py): a district whose towns all have
one holder is that holder's whole; one whose towns have several holders is split between them, each point of it
going to its nearest town (exact cells); a district without a town goes to its nearest town's holder. No districts:
the whole country is split by nearest town. Cut to the country's map shape, so a zone never spills over a border.
The recognised state's own ground draws nothing (the country is already on the map); every other holder's zone is
drawn and says how many towns it rests on, the module's date and the districts' level and year.

`MODULES` is ours: per module, the countries it is read for and the legend entry that is the state there (None:
every holder drawn — Palestine). Pure (no network): sources.py fetches the modules.
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache

from collections import Counter

import numpy as np
import shapely
from scipy.spatial import cKDTree
from shapely.geometry import MultiPoint, Point, shape

from monitor.geo import parse, world

URL = "https://en.wikipedia.org/wiki/Module:{}"
MODULES = {
    "Yemeni Civil War detailed map": {"YEM": "location dot red"},
    "2023 Sudanese Clashes detailed map": {"SDN": "location dot red"},
    "Myanmar Civil War detailed map": {"MMR": "location dot red"},
    "Somali Civil War detailed map": {"SOM": "location dot red", "SOL": "dot yellow ff4"},
    "Mali War detailed map": {"MLI": "location dot red", "BFA": "location dot red", "NER": "location dot red"},
    "Libyan Civil War detailed map": {"LBY": "dot green ff4"},            # the recognised government: Tripoli
    "Syrian Civil War detailed map": {"SYR": "map-dot-grey-68a"},
    "Central African Republic Civil War detailed map": {"CAF": "location dot red"},
    "Ethiopian wars and insurgencies detailed map": {"ETH": "location dot red"},
    "Israeli-Palestinian conflict detailed map": {"ISR": "location dot blue", "PSE": None, "LBN": "map-dot-grey-68a"},
}
DISTRICTS_OF = {"SOL": "SOM"}
# insurgencies no module draws (Burkina and Niger: the Mali War map marks few of their towns): UCDP's events show where
# each group fights. Not where a group only strikes from abroad (Israel, Saudi Arabia, Russia), nor where a map is drawn.
UCDP_PRESENCE = {"BFA", "NER", "NGA", "CMR", "TCD", "COD", "MOZ", "SSD", "KEN", "PAK", "AFG", "IRQ", "IND", "PHL",
                 "THA", "HTI"} | parse.CRIME          # … and where gangs and cartels fight (Brazil, Ecuador, the maras)
DISTRICTS_ALSO = {"COL"} | UCDP_PRESENCE   # districts read for another source than a module (COL: SIEVCAC)
SIEVCAC_MONTHS = 24                 # a group is ACTIVE where its cases fell in the last 24 months of SIEVCAC's data
# legend entries that are another STATE's forces (ours): their ground is painted as that state, its front traced
STATE_FORCES = {"Israel Defense Forces": "ISR", "Israel": "ISR", "Russian Armed Forces": "RUS",
                "Eritrean Defence Forces (EDF)": "ERI", "South Sudan People's Defence Forces": "SSD"}
NEAR_KM = 100        # a district with no marked town goes to the nearest town's holder only within this distance   # Somaliland: Somalia's districts, cut to its own shape
COLOURS = {"red": "#e74c3c", "darkred": "#8b1a1a", "lime": "#7cd34a", "green": "#2e8b57", "yellow": "#f1c40f",
           "blue": "#3b82f6", "grey": "#9aa0a6", "lightgrey": "#c8c8c8", "black": "#5a5f66", "purple": "#9b59b6",
           "orange": "#e67e22", "teal": "#14b8a6", "cyan": "#22d3ee", "magenta": "#d946ef", "deeppink": "#ff1493",
           "ochre": "#cc7722", "brown": "#8b5a2b", "pink": "#f472b6", "white": "#e6e6e6"}
_WORDS = sorted(COLOURS, key=len, reverse=True)


def stem(fname: str) -> str:
    """'Dot_green_ff4.svg' → 'dot green ff4' (the legend and the marks spell files differently)."""
    return re.sub(r"\.(svg|png|gif)$", "", fname.strip().lower().replace("_", " "))


def colour(fname: str) -> str | None:
    """The colour a mark file shows: 'Abm-lime-icon.png' → lime; Wikipedia's 0d0 / ff4 green dots are lime."""
    s = stem(fname).replace("dark red", "darkred").replace("gray", "grey")
    if re.search(r"dot green (0d0|ff4)", s):
        return "lime"
    if "dot yellow ff4" in s:
        return "yellow"
    found = [w for w in _WORDS if re.search(rf"(?<![a-z]){w}(?![a-z])", s)]
    return found[0] if found else None


def _is_actor(s: str) -> bool:
    return bool(re.search(r"dot|anim|ctl2", s)) and not re.search(r"\d+x\d+dot", s)


def _shared_mark(s: str) -> bool:
    return bool(re.search(r"anim|ctl2", s))


def _label(text: str) -> str:
    t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    t = re.sub(r"'{2,3}|&nbsp;|<[^>]+>|\b\d+px\b", " ", t)
    t = re.sub(r"^\s*(under (the )?control of (the )?)", "", t.strip(" ;,*:"), flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" ;,*:-")[:90]


def _holder(c: str, leg: dict[str, str]) -> str | None:
    """The one actor dot of a colour (green and lime stand in for each other when the legend has only one)."""
    for want in (c, {"green": "lime", "lime": "green"}.get(c)):
        dots = [k for k in leg if not _shared_mark(k) and colour(k) == want]
        if len(dots) == 1:
            return dots[0]
        if dots:
            return None
    return None


def _shared(s: str, leg: dict[str, str]) -> str | None:
    """'80x80-red-lime-anim' → 'CONTESTED: <red's holder> / <lime's holder>', from the legend's own dots."""
    names = []
    for c in [w for w in re.findall(r"[a-z]+", s.replace("dark red", "darkred")) if w in COLOURS]:
        if (k := _holder(c, leg)) is None:
            return None
        names.append(leg[k].split(" (")[0][:40])
    return f"{'CONTESTED' if 'anim' in s else 'MIXED'}: {' / '.join(names)}" if len(names) >= 2 else None


def legend(text: str) -> dict[str, str]:
    """{file stem: holder} from the module's caption — the dots (and contested / mixed marks) only."""
    cap = re.search(r"caption\s*=\s*\[(=*)\[(.*?)\]\1\]", text, re.S) or re.search(r'caption\s*=\s*"(.*?)"\s*,?\s*\n', text, re.S)
    out = {}
    if cap:
        for f, lab in re.findall(r"\[\[File:([^|\]]+)\|[^\]]*\]\]\s*(?:&nbsp;)?\s*((?:[^\[\n<*;]|\[\[[^\]]+\]\])*)",
                                 cap.group(cap.lastindex)):
            s = stem(f)
            if _is_actor(s) and s not in out:
                out[s] = _label(lab)
    for s in [k for k, v in out.items() if not v]:      # a shared mark the caption shows only as a picture
        if _shared_mark(s) and (lab := _shared(s, out)):
            out[s] = lab
        else:
            del out[s]
    return out


def marks(text: str, leg: dict[str, str]) -> tuple[list[tuple[float, float, str, str]], dict[str, int]]:
    """[(lon, lat, holder's legend stem, town)] — a mark's own file if the legend has it, else the one actor dot of
    its colour (an army base or a peak in the holder's colour), a contested / mixed mark named from its colours;
    `unmatched` counts the files that fit none (adds those shared marks to `leg`)."""
    out, unmatched = [], {}
    for block in re.findall(r"\{[^{}]*\}", text):
        lat = re.search(r"\blat\s*=\s*\"?(-?[\d.]+)", block)
        lon = re.search(r"\blong\s*=\s*\"?(-?[\d.]+)", block)
        mk = re.search(r"\bmark\s*=\s*\"([^\"]+)\"", block)
        if not (lat and lon and mk):
            continue
        s = stem(mk.group(1))
        if s not in leg and _shared_mark(s) and (lab := _shared(s, leg)):
            leg[s] = lab
        key = s if s in leg else None if _shared_mark(s) else _holder(colour(s) or "", leg)
        if key is None:
            unmatched[s] = unmatched.get(s, 0) + 1
            continue
        town = re.search(r"\blabel\s*=\s*\"([^\"]*)\"", block)
        out.append((float(lon.group(1)), float(lat.group(1)), key, _label(town.group(1)) if town else ""))
    return out, unmatched


def parse(raw: bytes) -> dict:
    """The fetched modules ({title: {text, rev}}) → per module its date, legend, marks and unmatched files."""
    out = {}
    for title, m in json.loads(raw).items():
        leg = legend(m["text"])
        pts, unmatched = marks(m["text"], leg)
        out[title] = {"rev": m.get("rev"), "legend": leg, "marks": pts, "unmatched": unmatched}
    return out


# ── drawing ──────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _shapes() -> dict:
    """{iso: the country's whole shape}: a country drawn in several features (France and Clipperton) is all of them."""
    out: dict[str, list] = {}
    for f in json.loads(world.WORLD_JSON.read_text(encoding="utf-8"))["features"]:
        out.setdefault(f["properties"]["iso"], []).append(shape(f["geometry"]))
    return {iso: g[0] if len(g) == 1 else shapely.union_all(g) for iso, g in out.items()}


def _units(districts: dict | None, iso: str, country) -> tuple[list, str | None]:
    """The country's districts cut to its map shape, and their level and year; none: the country itself."""
    d = (districts or {}).get(DISTRICTS_OF.get(iso, iso))
    units = [g for g in (world._poly(world._poly(shapely.make_valid(shape(s))).intersection(country))
                         for s in (d or {}).get("shapes", [])) if not g.is_empty]
    return (units, f"{d['level']} {d.get('year') or ''}".strip()) if units else ([country], None)


def _cells(unit, here: list) -> dict[str, list]:
    """A district its towns' holders share: each point of it to its nearest town (Voronoi cells, cut to it)."""
    at: dict[tuple, str] = {}
    for p in here:
        at.setdefault((p[0], p[1]), p[2])               # two marks on one spot: the first one's holder
    if len(at) == 1:
        return {next(iter(at.values())): [unit]}
    cells = shapely.voronoi_polygons(MultiPoint(list(at)), extend_to=unit, ordered=True)
    out: dict[str, list] = {}
    for xy, cell in zip(at, cells.geoms):
        if not (g := cell.intersection(unit)).is_empty:
            out.setdefault(at[xy], []).append(g)
    return out


def zones(title: str, mod: dict, districts: dict | None = None) -> list[dict]:
    """GeoJSON features: per country MODULES reads this module for, each non-state holder's ground."""
    feats = []
    for iso, state in MODULES.get(title, {}).items():
        country = _shapes().get(iso)
        if country is None or not mod["marks"]:
            continue
        xy = np.array([p[:2] for p in mod["marks"]], float)
        pts = [p for p, ok in zip(mod["marks"], shapely.contains_xy(country, xy[:, 0], xy[:, 1])) if ok]
        if not pts or all(p[2] == state for p in pts):
            continue
        units, edges = _units(districts, iso, country)
        k = math.cos(math.radians(country.centroid.y))
        tree = cKDTree([(p[0] * k, p[1]) for p in pts])
        px, py = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
        ground: dict[str, list] = {}
        for u in units:
            here = [pts[i] for i in np.nonzero(shapely.contains_xy(u, px, py))[0]]
            if len({p[2] for p in here}) > 1:
                for key, parts in _cells(u, here).items():
                    ground.setdefault(key, []).extend(parts)
                continue
            if here:
                key = here[0][2]
            else:                                   # no town in it: its nearest town's holder, when one is near
                c = u.representative_point()
                idx = np.atleast_1d(tree.query((c.x * k, c.y), k=min(5, len(pts)))[1])
                d, i = min((shapely.distance(u, Point(pts[j][0], pts[j][1])), j) for j in idx)
                if d * 111 > NEAR_KM:               # a desert district far from every marked town: the state's
                    continue
                key = pts[i][2]
            ground.setdefault(key, []).append(u)
        for key, parts in sorted(ground.items()):
            if key == state or (geo := world._geojson(shapely.union_all(parts))) is None:
                continue
            c = colour(key)
            feats.append({"type": "Feature", "geometry": geo,
                          "properties": {"name": mod["legend"].get(key, key), "kind": "contested" if _shared_mark(key) else "held",
                                         "holder": mod["legend"].get(key, key), "claimants": [iso], "backer": None,
                                         "state": STATE_FORCES.get(mod["legend"].get(key, key)),
                                         "src": "wikipedia", "module": title, "rev": (mod.get("rev") or "")[:10],
                                         "towns": sum(p[2] == key for p in pts), "edges": edges,
                                         "color": COLOURS.get(c or "", "#c0392b")}})
    return feats


def presence(d: dict, districts: dict | None) -> list[dict]:
    """Colombia's armed groups where SIEVCAC recorded their cases in its last SIEVCAC_MONTHS: each municipality to
    the group with most cases there, a group's municipalities as one area — where it is ACTIVE (kind "presence"), not a
    line it holds. Nothing without the municipalities (the whole country would read as theirs)."""
    cases = d.get("cases") or []
    if not cases:
        return []
    end = max(c[0] * 12 + c[1] for c in cases)
    cases = [c for c in cases if c[0] * 12 + c[1] > end - SIEVCAC_MONTHS]
    first, last = divmod(end - SIEVCAC_MONTHS, 12), divmod(end - 1, 12)
    return _active("COL", [c[2:5] for c in cases], districts, "sievcac",
                   f"CASES {first[0]}-{first[1] + 1:02d} TO {last[0]}-{last[1] + 1:02d}")


def ucdp_presence(d: dict, districts: dict | None, drawn=None) -> list[dict]:
    """UCDP_PRESENCE's armed groups where UCDP placed their fighting this year (`parse.groups`): each district to
    the group with most events there — ACTIVE, not a line held. A district mostly inside a zone a conflict map
    drew (`drawn`) is left to that map."""
    by: dict[str, list] = {}
    for x, y, g, iso in d.get("groups") or []:
        if iso in UCDP_PRESENCE:
            by.setdefault(iso, []).append((x, y, g))
    rev = f"EVENTS {(d.get('first') or '')[:7]} TO {(d.get('last') or '')[:7]}"
    return [f for iso in sorted(by) for f in _active(iso, by[iso], districts, "ucdp", rev, drawn)]


def _active(iso: str, pts: list, districts: dict | None, src: str, rev: str, drawn=None) -> list[dict]:
    """Each of the country's districts to the group with most of `pts` ([lon, lat, group]) inside it, a group's
    districts as one area of kind "presence". Nothing without districts (the whole country would read as theirs)."""
    country = _shapes().get(iso)
    if not pts or country is None:
        return []
    units, level = _units(districts, iso, country)
    if not level:
        return []
    xs, ys = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
    ground: dict[str, list] = {}
    for u in units:
        here = Counter(pts[i][2] for i in np.nonzero(shapely.contains_xy(u, xs, ys))[0])
        if here and not (drawn is not None and shapely.area(shapely.intersection(u, drawn)) > u.area / 2):
            ground.setdefault(max(sorted(here), key=here.get), []).append(u)
    return [{"type": "Feature", "geometry": world._geojson(shapely.simplify(shapely.union_all(us), world.ZTOL)),
             "properties": {"name": g, "kind": "presence", "holder": g, "claimants": [iso], "backer": None,
                            "src": src, "rev": rev, "towns": len(us), "edges": level}}
            for g, us in sorted(ground.items())]
