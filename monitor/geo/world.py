"""The world map the GEO screen draws: Natural Earth 1:10m admin-0 countries (public domain), simplified GeoJSON the
browser's map engine (vendored MapLibre GL) projects (web/app/geo/world.json, tracked: users never build it), plus
the country table every source is matched against (monitor/geo/countries.json, tracked).

`python -m monitor geo map` rebuilds both from Natural Earth's GeoJSON. Simplifying and name matching are pure.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3

import numpy as np
import unicodedata
from functools import lru_cache
from pathlib import Path

import shapely
from shapely.geometry import MultiPolygon, Point, Polygon, mapping, shape

from monitor import config

WORLD_JSON = config.WEB_DIR / "app" / "geo" / "world.json"
LAND_JSON = config.WEB_DIR / "app" / "geo" / "land.json"      # the map's fills: world.json reaching into the sea
SEA = 0.2                                  # how far a fill reaches past Natural Earth's coast (degrees)
COAST_R = 0.03                             # ° — around where a land border meets the sea, the sea goes to the nearer
COAST_STEP = 0.0005                        #     precise coast, its points this far apart (~50 m)
ISLAND_NEAR = 1.0                          # ° a small island (not in the countries' file) joins the nearest country within
ISLAND_CLEAR = 1.25                        # … unless another is nearly as near (× the nearest's distance): left blank
ISLAND_FAR = 3.0                           # ° a remote atoll joins its nearest country this far …
ISLAND_FAR_CLEAR = 2.0                     # … when every other is at least twice as far (a sovereign's own territories aside)
CLAIMS_JSON = config.WEB_DIR / "app" / "geo" / "claims.json"     # claim lines at sea (the nine-dash line)
BORDERS_JSON = config.WEB_DIR / "app" / "geo" / "borders.json"   # the lines two countries share: what the map strokes
COUNTRIES_JSON = Path(__file__).with_name("countries.json")
TOL = 0.02                                 # simplifying tolerance in degrees (~2 km)
BORDER_TOL = 0.005                         # the countries' own: ~500 m, under a pixel at zoom 7 (rivers stay rivers)
ND = 3                                     # decimals the build files keep (~100 m: world.json, land.json …)
ZND = 4                                    # decimals of what the map draws over the precise tiles (zones, fronts: ~11 m)
ZTOL = 0.0005                              # ° those are simplified by (≤ ~60 m: at 0.01 a zone grew km-long spikes)


def _poly(g):
    """The polygonal parts of a geometry (make_valid may hand back lines beside them), as one geometry."""
    parts = [x for x in shapely.get_parts(shapely.get_parts(g)) if isinstance(x, Polygon) and x.area > 0]
    return MultiPolygon(parts) if len(parts) != 1 else parts[0]


def clip(g, x0: float, y0: float, x1: float, y1: float):
    """g cut to a rectangle: GEOS's fast cut, else (it refuses a ring the cut leaves degenerate: "Invalid number of
    points in LinearRing found 3", 25 minutes into geo map) the exact intersection."""
    try:
        return shapely.clip_by_rect(g, x0, y0, x1, y1)
    except shapely.errors.GEOSException:
        return shapely.intersection(shapely.make_valid(g), shapely.box(x0, y0, x1, y1))


def _geojson(g, nd: int = ZND) -> dict | None:
    """A geometry snapped to an nd-decimal grid as GeoJSON lists, kept valid (a part that snaps to nothing goes); None
    when empty. Rounded alone, an islet fell to too few points and repairing that refused (Glorioso Islands)."""
    g = shapely.set_precision(g if g.is_valid else shapely.make_valid(g), 10.0 ** -nd)
    g = _poly(shapely.transform(g, lambda a: a.round(nd)))     # the grid's floats written as nd decimals
    if g.is_empty:
        return None
    return json.loads(json.dumps(mapping(g)))


def _geojson_lines(g, tol: float = ZTOL, nd: int = ZND) -> dict | None:
    """Lines as GeoJSON at the map's precision (nd decimals), simplified by tol."""
    g = shapely.simplify(shapely.transform(g, lambda a: a.round(nd)), tol)
    return None if g.is_empty else json.loads(json.dumps(mapping(g)))


def simplify(geometry: dict, tol: float = ZTOL) -> dict | None:
    """One Polygon / MultiPolygon simplified for the map (rings never collapse or cross). Pure."""
    return _geojson(shapely.simplify(_poly(shapely.make_valid(shape(geometry))), tol, preserve_topology=True))


def _iso3(p: dict) -> str:
    """ISO 3166 alpha-3, else Natural Earth's own code (Kosovo KOS, Somaliland SOL, N. Cyprus CYN)."""
    for k in ("ISO_A3_EH", "ISO_A3", "ADM0_A3"):
        v = p.get(k)
        if v and v != "-99":
            return v
    return p["ADM0_A3"]


def norm(name: str) -> str:
    """Match key for a country name: no accents, no '(…)' aside, no 'the', letters only."""
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\(.*?\)", " ", s).replace("&", " and ")
    s = re.sub(r"\bthe\b", " ", s)
    return re.sub(r"[^a-z]", "", s)


# Names sources use that Natural Earth spells otherwise (UCDP, GPR, the EU sanctions map, Yahoo profiles)
ALIASES = {
    "COD": ("DR Congo", "Congo, Dem. Rep.", "Congo, D.R.", "Democratic Republic of the Congo", "Congo-Kinshasa", "Zaire"),
    "AUS": ("Australia", "Christmas Island"), "FRA": ("France", "French Guiana"),   # + territories NE draws inside them
    "COG": ("Congo", "Republic of the Congo", "Congo, Rep.", "Congo-Brazzaville"),
    "CIV": ("Ivory Coast", "Cote d'Ivoire"), "BIH": ("Bosnia-Herzegovina", "Bosnia and Herzegovina"),
    "USA": ("United States", "United States of America", "USA", "US"), "GBR": ("United Kingdom", "UK", "Great Britain"),
    "RUS": ("Russia", "Russian Federation"), "KOR": ("South Korea", "Korea, Rep.", "Republic of Korea", "Korea"),
    "PRK": ("North Korea", "Korea, Dem. Rep.", "DPRK"), "IRN": ("Iran", "Iran, Islamic Rep."),
    "SYR": ("Syria", "Syrian Arab Republic"), "MMR": ("Myanmar", "Burma"), "CZE": ("Czechia", "Czech Republic"),
    "SWZ": ("Eswatini", "Swaziland", "Kingdom of eSwatini"), "MKD": ("North Macedonia", "Macedonia, FYR"),
    "TUR": ("Turkey", "Turkiye", "Türkiye"), "VNM": ("Vietnam", "Viet Nam"), "LAO": ("Laos", "Lao PDR"),
    "TWN": ("Taiwan", "Chinese Taipei"), "PSE": ("Palestine", "State of Palestine", "West Bank and Gaza"),
    "CPV": ("Cape Verde", "Cabo Verde"), "TLS": ("East Timor", "Timor-Leste"), "YEM": ("Yemen", "Yemen, Rep."),
    "EGY": ("Egypt", "Egypt, Arab Rep."), "VEN": ("Venezuela", "Venezuela, RB"), "SVK": ("Slovakia", "Slovak Republic"),
    "KGZ": ("Kyrgyzstan", "Kyrgyz Republic"), "GMB": ("Gambia", "Gambia, The"), "BHS": ("Bahamas", "Bahamas, The"),
    "HKG": ("Hong Kong", "Hong Kong SAR, China"), "MAC": ("Macao", "Macau"), "MDA": ("Moldova",),
    "TZA": ("Tanzania",), "LBY": ("Libya", "Libyan Arab Jamahiriya"), "BOL": ("Bolivia",), "BRN": ("Brunei", "Brunei Darussalam"),
    "KOS": ("Kosovo",), "SSD": ("South Sudan",), "CAF": ("Central African Republic", "CAR"),
}


FINER = ("MCO",)       # Natural Earth draws these far off the truth (Monaco 18.8 km², really 2.02): geoBoundaries' outline


def finer(countries_geojson: dict, outlines: dict) -> dict:
    """The countries' file with each `outlines` country's outline (iso → GeoJSON geometry) in place of Natural Earth's:
    what Natural Earth gave it beyond goes to the neighbour sharing the longest border with it, what it lacked comes
    from its neighbours. Pure."""
    feats = [dict(f) for f in countries_geojson["features"]]
    geoms = [shapely.make_valid(shape(f["geometry"])) if f.get("geometry") else None for f in feats]
    for iso, outline in outlines.items():
        i = next((k for k, f in enumerate(feats) if f.get("geometry") and _iso3(f["properties"]) == iso), None)
        if i is None:
            continue
        old, new = geoms[i], shapely.make_valid(shape(outline))
        near = [k for k, g in enumerate(geoms) if k != i and g is not None and g.intersects(shapely.buffer(old, 0.01))]
        if not near:
            continue
        edge = lambda k: shapely.intersection(shapely.boundary(old), shapely.buffer(geoms[k], 1e-4)).length
        best = max(near, key=edge)
        for k in near:
            geoms[k] = shapely.difference(geoms[k], new)
        geoms[best] = shapely.union(geoms[best], shapely.difference(old, new))
        geoms[i] = new
        for k in [*near, i]:
            feats[k] = {**feats[k], "geometry": mapping(_poly(geoms[k]))}
    return {**countries_geojson, "features": feats}


def build(countries_geojson: dict) -> tuple[dict, dict]:
    """(web/app/geo/world.json, monitor/geo/countries.json) from Natural Earth admin-0 countries. Pure. One shape a
    country (Baikonur's lease was a ring inside Kazakhstan, Clipperton a second France); a territory under another
    state (Greenland, Puerto Rico, Hong Kong — not a lease, not an undetermined area) names it (`sov`) and takes its
    map colour."""
    src = [f for f in countries_geojson["features"] if f.get("geometry")]
    # simplified as one coverage: a border two countries share is simplified once, so they never gap or overlap
    shapes = shapely.coverage_simplify([_poly(shapely.make_valid(shape(f["geometry"]))) for f in src], BORDER_TOL)
    sovs = {f["properties"].get("SOV_A3"): _iso3(f["properties"]) for f in src
            if f["properties"].get("ADMIN") == f["properties"].get("SOVEREIGNT")}
    parts, table = {}, {}
    for f, g in zip(src, shapes):
        p = f["properties"]
        iso = _iso3(p)
        if _geojson(g, ND) is None:
            continue                            # mc: Natural Earth's map colour (1-9, neighbours differ)
        parts.setdefault(iso, []).append((g, p.get("MAPCOLOR9") or 0, p.get("POP_EST") or 0))
        sov = sovs.get(p.get("SOV_A3")) if p.get("TYPE") in ("Dependency", "Country", "Disputed") else None
        names = {p.get(k) for k in ("NAME", "NAME_LONG", "ADMIN", "FORMAL_EN", "NAME_CIAWF", "NAME_SORT",
                                    "NAME_ALT", "GEOUNIT", "SUBUNIT", "BRK_NAME") if p.get(k)}
        names |= set(ALIASES.get(iso, ()))
        iso2 = next((p[k] for k in ("ISO_A2_EH", "ISO_A2") if p.get(k) and p[k] != "-99"), None)
        prev = table.get(iso)                  # a territory sharing the code (Ashmore Is. = AUS): the country
        if prev and (prev["pop"] or 0) >= (p.get("POP_EST") or 0):   # is the most populous, aliases pooled
            prev["aliases"] = sorted(set(prev["aliases"]) | names)
            continue
        if prev:
            names |= set(prev["aliases"])
        table[iso] = {"name": ALIASES[iso][0] if iso in ALIASES else p.get("NAME"), "iso2": iso2,
                      "lon": round(p.get("LABEL_X") or 0, 2), "lat": round(p.get("LABEL_Y") or 0, 2),
                      "rank": p.get("LABELRANK"), "continent": p.get("CONTINENT"), "region": p.get("SUBREGION"),
                      "pop": p.get("POP_EST"), "gdp_musd": p.get("GDP_MD"), "aliases": sorted(names),
                      **({"sov": sov} if sov and sov != iso else {})}
    mc = {iso: max(v, key=lambda x: x[2])[1] for iso, v in parts.items()}      # its most populous unit's colour
    feats = [{"type": "Feature", "id": k, "geometry": _geojson(shapely.union_all([g for g, _, _ in v]), ND),
              "properties": {"iso": iso, "mc": mc.get(table[iso].get("sov"), mc[iso])}}
             for k, (iso, v) in enumerate(parts.items())]
    return ({"type": "FeatureCollection", "source": "Natural Earth 1:10m admin-0 countries (public domain)",
             "features": feats}, dict(sorted(table.items())))


@lru_cache(maxsize=1)
def countries() -> dict:
    """iso3 → {name, iso2, x, y, continent, region, pop, gdp_musd, aliases} (tracked; `geo map` rebuilds it)."""
    return json.loads(COUNTRIES_JSON.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _index() -> dict[str, str]:
    idx = {}
    for iso, c in countries().items():
        for n in (iso, c.get("iso2"), *c["aliases"]):
            if n:
                idx.setdefault(norm(n), iso)
    for iso, names in ALIASES.items():          # read live too: a new spelling needs no map rebuild
        for n in names:
            idx.setdefault(norm(n), iso)
    return idx


def iso3(name_or_code) -> str | None:
    """A country name (any spelling a source uses) or ISO-2/3 code → ISO-3; None when unknown."""
    if name_or_code is None:
        return None
    s = str(name_or_code).strip()
    if len(s) == 3 and s.upper() in countries():
        return s.upper()
    if len(s) == 2:                         # ISO-2, else a two-letter alias ("UK": the broker universe's Britain)
        up = s.upper()
        hit = next((iso for iso, c in countries().items() if c.get("iso2") == up), None)
        if hit:
            return hit
    return _index().get(norm(s))


DISPUTED_JSON = Path(__file__).with_name("disputed.json")
# Natural Earth's disputed areas, corrected where the ground has changed since its release (facts, dated):
# Artsakh — retaken by Azerbaijan in September 2023, dissolved 1 January 2024: no longer a separate area.
# The Donetsk / Luhansk 2014 lines and Crimea are superseded by DeepStateMap's daily line when it answers.
DROP = {"Artsakh", "Taiwan", "Hans Island"}   # dissolved 2023-24 · a state of its own here · split by treaty 2022
SUPERSEDED_BY_DEEPSTATE = {"Crimea", "Donetsk People's Republic", "Luhansk People's Republic"}
BACKER = {"Abkhazia": "RUS", "South Ossetia": "RUS", "Transnistria": "RUS", "N. Cyprus": "TUR"}
# holder, claimants where Natural Earth's note is silent or outdated (Russia annexed both in September 2022)
FIX = {"North Borneo": ("MYS", ["PHL"]), "Donetsk People's Republic": ("RUS", ["UKR"]),
       "Luhansk People's Republic": ("RUS", ["UKR"]), "Scarborough Reef": ("CHN", ["PHL", "TWN"])}   # China since 2012


def _note(note: str, own: str) -> tuple[str | None, list[str]]:
    """'Admin. by India; Claimed by China' → ('IND', ['CHN']); 'Self admin.; Claimed by Georgia' → (own, ['GEO'])."""
    holder, claimants = None, []
    for part in (x.strip() for x in str(note or "").split(";")):
        low = part.lower()
        if low.startswith("self admin"):
            holder = own
        elif low.startswith(("admin. by ", "admin by ")):        # "… by New Caledonia for France": France
            holder = iso3(re.split(" by ", part, maxsplit=1, flags=re.I)[1].split(" for ")[-1])
        elif low.startswith("claimed by "):
            for name in re.split(r",| and ", part[len("claimed by "):]):
                c = iso3(name.strip().removeprefix("the ").replace("Azer.", "Azerbaijan"))
                if c:
                    claimants.append(c)
    return holder, claimants


def land_fill(world_geojson: dict, islands: list | None = None, sov: dict | None = None) -> dict:
    """The map's fills: each country with the sea beside it up to SEA, every patch of that sea to the country of the
    nearest coast (Voronoi cells of the coast's points). The base map's water, drawn over them, then makes the exact
    coast — bays Natural Earth fills in, islands it leaves out take their country's colour. Pure. world.json stays the
    shapes the gathering reads."""
    feats = world_geojson["features"]
    geoms = [shape(f["geometry"]) for f in feats]
    ground = shapely.union_all(geoms)          # not coverage_union: Natural Earth's Bir Tawil and Halayib overlap
    sea = shapely.difference(shapely.simplify(shapely.buffer(ground, SEA, quad_segs=2), SEA / 10), ground)
    pts = [shapely.get_coordinates(shapely.segmentize(shapely.boundary(g), 0.05)) for g in geoms]
    who = np.concatenate([np.full(len(p), i) for i, p in enumerate(pts)])
    pts = np.vstack(pts)
    _, inv, n = np.unique(np.round(pts, 7), axis=0, return_inverse=True, return_counts=True)
    coast = n[inv.ravel()] == 1                # a point two countries share is on a land border, not the coast
    # one point a spot (near-twins break the Voronoi), its first owner
    pts, first = np.unique(np.round(pts[coast], 5), axis=0, return_index=True)
    who = who[coast][first]
    cells = shapely.voronoi_polygons(shapely.multipoints(pts), extend_to=shapely.box(-200, -100, 200, 100))
    cells = shapely.make_valid(np.array(shapely.get_parts(cells)))
    # each cell to the one point inside it (GEOS's `ordered` mismatches cells when points are collinear, and a
    # degenerate cell made valid can swallow many: it is left out)
    ci, pi = shapely.STRtree(shapely.points(pts)).query(cells, predicate="contains")
    one = np.bincount(ci, minlength=len(cells))[ci] == 1
    owner = np.full(len(cells), -1)
    owner[ci[one]] = who[pi[one]]
    extra: dict[int, list] = {}                # Natural Earth's minor islands: the countries' file leaves them out
    tree = shapely.STRtree(geoms)
    kin = lambda j: (sov or {}).get(feats[j]["properties"]["iso"]) or feats[j]["properties"]["iso"]     # Åland's is Finland
    for isl in islands or []:
        near = sorted((shapely.distance(isl, geoms[j]), int(j)) for j in tree.query(isl, predicate="dwithin", distance=2 * ISLAND_FAR))
        if not near or near[0][0] > ISLAND_FAR:
            continue
        d, i = near[0]
        rival = next((e for e, j in near[1:] if kin(j) != kin(i)), None)
        if rival is None or rival > (ISLAND_CLEAR if d <= ISLAND_NEAR else ISLAND_FAR_CLEAR) * d:
            extra.setdefault(i, []).append(isl)
    out = []
    for i, (f, g) in enumerate(zip(feats, geoms)):
        mine = cells[owner == i]
        strip = shapely.intersection(shapely.union_all(mine, grid_size=1e-6), sea) if len(mine) else None
        whole = g if strip is None or strip.is_empty else shapely.union(g, strip)
        if i in extra:
            whole = shapely.union_all([whole, *extra[i]], grid_size=1e-6)
        out.append({**f, "geometry": _geojson(whole, ND)})
    return {**world_geojson, "features": [f for f in out if f["geometry"]]}


def shared_lines(shapes: dict) -> list[tuple]:
    """(a, b, line) for every two countries (iso → shape) sharing a border: the line they share — not their coasts,
    not the antimeridian's cut through Chukotka or Fiji (a ring's own edge, shared with no one). Pure."""
    isos = list(shapes)
    geoms = [shapes[i] for i in isos]
    tree, out = shapely.STRtree(geoms), []
    for i, g in enumerate(geoms):
        for j in tree.query(g, predicate="intersects"):
            if j <= i:
                continue
            shared = shapely.intersection(shapely.boundary(g), shapely.boundary(geoms[j]))
            parts = [p for p in shapely.get_parts(shared) if p.geom_type == "LineString"]
            if parts:
                out.append((isos[i], isos[j], shapely.line_merge(shapely.multilinestrings(parts))))
    return out


def land_borders(world_geojson: dict) -> dict:
    """The lines two countries share, as the map's GeoJSON (a wrapping map drew the 180° cut as a line). Pure."""
    shapes = {f["properties"]["iso"]: shape(f["geometry"]) for f in world_geojson["features"]}
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"a": a, "b": b},
         "geometry": json.loads(json.dumps(mapping(shapely.transform(line, lambda x: x.round(ND)))))}
        for a, b, line in shared_lines(shapes)]}


def _nearest(rest, cands: dict) -> dict:
    """`rest` shared out to the nearest of `cands` (key → shape): Voronoi cells of their outlines' points."""
    env = shapely.buffer(shapely.envelope(rest), 1)
    pts, who = [], []
    for k, g in cands.items():
        c = shapely.get_coordinates(shapely.segmentize(shapely.intersection(shapely.boundary(g), env), 0.01))
        pts.append(c)
        who += [k] * len(c)
    if not who:
        return {min(cands, key=lambda k: shapely.distance(rest, cands[k])): rest}
    pts, first = np.unique(np.round(np.vstack(pts), 6), axis=0, return_index=True)
    who = [who[i] for i in first]
    if len(set(who)) == 1:
        return {who[0]: rest}
    cells = shapely.make_valid(np.array(shapely.get_parts(shapely.voronoi_polygons(shapely.multipoints(pts), extend_to=env))))
    ci, pi = shapely.STRtree(shapely.points(pts)).query(cells, predicate="contains")
    one = np.bincount(ci, minlength=len(cells))[ci] == 1          # a cell with its one point (as land_fill: collinear
    mine: dict = {}                                               # points leave degenerate cells, those go below)
    for c, i in zip(ci[one], pi[one]):
        mine.setdefault(who[i], []).append(cells[c])
    got = {k: g for k, v in mine.items() if not (g := _poly(shapely.intersection(rest, shapely.union_all(v)))).is_empty}
    left = _poly(shapely.difference(rest, shapely.union_all(list(got.values())))) if got else rest
    for part in shapely.get_parts(left):
        k = min(cands, key=lambda k: shapely.distance(part, cands[k]))
        got[k] = shapely.union(got[k], part) if k in got else part
    return got


THIN = 0.03        # ° — Natural Earth's ground in another country of the precise source counts only thicker than twice this


# OpenStreetMap's outlines where Natural Earth's lines inside one precise country are ~1 km coarse: our iso →
# (relation, the longitudes it is cut to) — Cyprus's north, the UN buffer zone, the British bases (one relation); in
# this order where two overlap
OSM_UNITS = {"WSB": (3263728, (32.0, 33.3)), "ESB": (3263728, (33.3, 34.6)), "CNM": (3263909, None), "CYN": (2514541, None),
             "HKG": (913110, None), "MAC": (1867188, None), "GIB": (1278736, None), "KOS": (2088990, None),
             "USG": (20058275, None)}
# not taken: OSM's West Bank is Areas A and B (not the Green Line), its Somaliland the colonial claim to 49° E (Natural
# Earth's line is the ground held) — they would change who holds what, not how precisely
# the breakaways Natural Earth draws ~1 km coarse, by its name → OpenStreetMap's relation (source "osm_areas")
OSM_AREAS = {"Transnistria": 65335, "Abkhazia": 1152720, "South Ossetia": 1152717}


def osm_relations(overpass: dict) -> dict:
    """{relation id: its area} from an Overpass answer (`out geom`): the rings its outer ways close — in any order, any
    direction — less those of its inner ways. Pure."""
    def area(lines):
        if not lines:
            return Polygon()
        return shapely.union_all(list(shapely.get_parts(shapely.polygonize(list(shapely.get_parts(shapely.union_all(lines)))))))
    out = {}
    for e in overpass.get("elements", []):
        if e.get("type") != "relation":
            continue
        ways = {"outer": [], "inner": []}
        for m in e.get("members", []):
            if m.get("type") == "way" and m.get("role") in ways and len(m.get("geometry") or []) > 1:
                ways[m["role"]].append(shapely.LineString([(p["lon"], p["lat"]) for p in m["geometry"]]))
        g = _poly(shapely.make_valid(shapely.difference(area(ways["outer"]), area(ways["inner"]))))
        if not g.is_empty:
            out[e["id"]] = g
    return out


def with_osm(units: dict, osm: dict, which: dict = OSM_UNITS, first=None) -> dict:
    """Our units (iso → shape) drawn with OpenStreetMap's outlines (`osm`: relation → area; `which`: iso → (relation,
    longitudes or None)), each taking what an earlier one (`first`, else `which`'s order) leaves; what Natural Earth
    gave them beyond that goes to the unit beside it that is not redrawn (the south of Cyprus). A unit whose relation
    is missing keeps Natural Earth's. Pure."""
    new, taken = {}, Polygon()
    for iso in first or which:
        rel, lons = which[iso]
        if iso not in units or rel not in osm:
            continue
        g = osm[rel] if lons is None else clip(osm[rel], lons[0], -90, lons[1], 90)
        if not (g := _poly(shapely.difference(g, taken))).is_empty:
            new[iso], taken = g, shapely.union(taken, g)
    if not new:
        return units
    old = shapely.union_all([units[k] for k in new])
    out = {k: new.get(k, v) for k, v in units.items()}
    heirs = [k for k, v in units.items() if k not in new and shapely.intersects(v, shapely.union(old, taken))]
    for k in heirs:
        out[k] = _poly(shapely.difference(units[k], taken))
    for part in shapely.get_parts(shapely.difference(old, taken)) if heirs else []:
        touch = shapely.buffer(part, 1e-6)
        k = max(heirs, key=lambda h: shapely.intersection(touch, out[h]).area)
        out[k] = _poly(shapely.union(out[k], part))
    return out


# where the precise source draws the legal line, not who holds the ground, and no Natural Earth dispute says so: a
# point in each piece Natural Earth's unit keeps (Kafia Kingi, Heglig, the Wadi Halfa salient — all administered by Sudan)
DE_FACTO = {"SDN": [(24.14, 9.25), (29.58, 9.99), (31.39, 22.1)]}


def held_areas(*geojsons: dict) -> list[tuple[str, object]]:
    """Natural Earth's breakaway / disputed areas with the holder their note names ('Admin. by India' → IND, 'Self
    admin.' → the area as a country of ours: Somaliland): [(holder, shape)]; one nobody is said to hold, none. Pure."""
    out = []
    for gj in geojsons:
        for f in gj["features"]:
            p = f["properties"]
            name = (p.get("BRK_NAME") or p.get("NAME") or "").strip("\ufeff ")
            holder = (FIX.get(name) or _note(p.get("NOTE_BRK"), "SELF"))[0]
            holder = iso3(name) if holder == "SELF" else holder
            if holder and f.get("geometry"):
                out.append((holder, _poly(shapely.make_valid(shape(f["geometry"])))))
    return out


def precise(units: dict, groups: dict, held: list = (), de_facto: dict | None = None) -> dict:
    """Our countries (`units`: iso → Natural Earth shape) drawn with a precise source's outlines (`groups`: its
    countries, which tile the land with no gap) — de facto borders. Each of its pieces of land is cut along Natural
    Earth's lines between the units of ours on it: a unit of ours whose most ground is in that country takes its share
    whatever its shape (Cyprus: the north, the thin UN buffer zone, the British bases). Another takes ground there only
    where a dispute area says it holds it (`held` [(iso, shape)]: Crimea, Ilemi, Abyei) or a `de_facto` point (DE_FACTO)
    marks the piece — elsewhere the precise line is the de facto one, Natural Earth's the error (Libya–Chad 9 km off the
    treaty line, China's treaty gains) — and only thicker than 2 × THIN (a thin strip goes to whoever is nearest:
    Menton). In the source's own disputed areas, which no country of ours owns (the southern Kurils, Aksai Chin), Natural
    Earth decides: its thick ground, or most of a piece none of that area's own is on. A country of ours the source
    lacks keeps Natural Earth's shape. Pure."""
    de_facto = DE_FACTO if de_facto is None else de_facto
    holds: dict[str, list] = {}
    for iso, g in held:
        holds.setdefault(iso, []).append(g)
    keys = list(groups)
    groups = {k: _poly(shapely.make_valid(groups[k])) for k in keys}          # geoBoundaries' rings touch themselves
    rough = shapely.make_valid(shapely.simplify(np.array([groups[k] for k in keys]), 0.01))
    tree, isos = shapely.STRtree(rough), list(units)
    exact = shapely.STRtree([groups[k] for k in keys])     # not `rough` where it counts: it smooths a nook or the Vatican away
    utree = shapely.STRtree([units[i] for i in isos])
    owner = {}
    for iso, u in units.items():
        big = u.area > 1                                    # small: exact (the Vatican is 0.007°)
        best = [(shapely.intersection(u, rough[j] if big else groups[keys[j]]).area, keys[j])
                for j in (tree if big else exact).query(u, predicate="intersects")]
        if best and max(best)[0] > 0:
            owner[iso] = max(best)[1]
    out: dict = {}
    for k in keys:
        mine = [iso for iso, o in owner.items() if o == k]
        for part in shapely.get_parts(groups[k]):
            on = {iso: _poly(shapely.intersection(part, units[iso])) for iso in (isos[j] for j in utree.query(part, predicate="intersects"))}
            real = {iso: g for iso, g in on.items() if iso in mine and not g.is_empty}
            for iso, g in on.items():           # most of the piece: only where none of its country's own is on it (Kurils)
                if iso in mine:
                    continue
                most = [c for c in shapely.get_parts(g) if not real and c.area >= part.area / 2]
                if mine:                        # a country of ours: what a dispute says it holds, or a known de facto piece
                    keep = [_poly(safe(shapely.intersection, g, h)) for h in holds.get(iso, []) if shapely.intersects(h, part)]
                    keep += [c for c in shapely.get_parts(g) if any(c.contains(Point(x)) for x in de_facto.get(iso, ()))]
                    g = _poly(union_all(keep)) if keep else shapely.Polygon()
                # else only what is thicker than 2 × THIN — not a whole strip one wide spot passes (the Danube)
                thick = _poly(shapely.intersection(shapely.buffer(shapely.buffer(g, -THIN, quad_segs=1), THIN, quad_segs=1), g))
                if not (g := _poly(union_all([*most, thick]))).is_empty:
                    real[iso] = g
            if not real:                        # land Natural Earth leaves out: to the nearest of that country's
                iso = (min(mine, key=lambda i: shapely.distance(part, units[i])) if mine
                       else isos[utree.query_nearest(part)[0]])
                out.setdefault(iso, []).append(part)
                continue
            rest = shapely.difference(part, shapely.union_all(list(real.values())))
            for iso, g in (_nearest(rest, real) if len(real) > 1 and not rest.is_empty else
                           {next(iter(real)): rest} if not rest.is_empty else {}).items():
                real[iso] = shapely.union(real[iso], g)
            for iso, g in real.items():
                out.setdefault(iso, []).append(g)
    res = {iso: _poly(shapely.make_valid(shapely.union_all(v))) for iso, v in out.items()}
    for iso, u in units.items():                # Natural Earth's own (an atoll the source leaves out: Clipperton)
        if iso not in res:
            near = [groups[keys[j]] for j in exact.query(u, predicate="intersects")]
            if not (g := _poly(shapely.difference(u, shapely.union_all(near)) if near else u)).is_empty:
                res[iso] = g
            continue
        alone = [p for p in shapely.get_parts(u) if not len(exact.query(p, predicate="intersects"))]
        if alone:
            res[iso] = _poly(shapely.union(res[iso], shapely.union_all(alone)))
    return res


def osm_countries(path: Path) -> dict:
    """OpenStreetMap's countries as Overture Maps serves them (division_area, subtype country, class land), kept by
    tools/overture_countries.py in save_precise's file: ISO alpha-2 → shape. Ground two draw (the Southern Patagonian Ice Field, the
    Moselle condominium, Kosovo in Serbia's) goes to the smaller: precise() wants outlines tiling the land once, and
    Natural Earth's units then decide who holds it. Their borders follow the rivers and coasts CGAZ cut across (Kyé-Ossi:
    a median 133 m off, up to 2.3 km)."""
    out = {k: g if g.is_valid else _poly(shapely.make_valid(g)) for k, g in load_precise(path).items()}
    keys = sorted(out, key=lambda k: out[k].area)
    tree = shapely.STRtree([out[k] for k in keys])
    for i, k in enumerate(keys):
        taken = [out[keys[j]] for j in tree.query(out[k], predicate="intersects") if j < i]
        if taken:
            out[k] = _poly(shapely.difference(out[k], shapely.union_all(taken)))
    return {k: g for k, g in out.items() if not g.is_empty}


def fill_gaps(fine: dict, coarse: dict) -> dict:
    """The precise source's countries (`fine`) plus, as group "<key>*", the coarse source's ground none of them covers,
    piece by piece where thicker than 2 × THIN — the land the precise source keeps in rows we did not read (French
    Guiana, Hong Kong, Åland), never a strip where the two draw a border apart. Pure."""
    tree, out = shapely.STRtree(list(fine.values())), dict(fine)
    vals = list(fine.values())
    for k, g in coarse.items():
        g = g if g.is_valid else _poly(shapely.make_valid(g))         # geoBoundaries' rings touch themselves
        near = [vals[j] for j in tree.query(g, predicate="intersects")]
        rest = _poly(shapely.difference(g, shapely.union_all(near))) if near else g
        keep = [p for p in shapely.get_parts(rest) if not shapely.buffer(p, -THIN, quad_segs=1).is_empty]
        if keep:
            out[f"{k}*"] = _poly(shapely.union_all(keep))
    return out


def cgaz(path: Path) -> dict:
    """geoBoundaries' CGAZ countries (a GeoPackage: sqlite rows, each a small header then WKB) → shapeGroup → shape."""
    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT shapeGroup, geom FROM globalADM0").fetchall()
    out: dict = {}
    for k, b in rows:
        g = shapely.from_wkb(bytes(b[8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(b[3] >> 1) & 7]:]))   # envelope by its flag
        out[k] = shapely.union(out[k], g) if k in out else g
    return out


SKERRY = 1e-4      # ° ² (~1 km²): world.json leaves out a country's smaller islands but its largest (the tiles keep all)


def coarse(world_geojson: dict, precise_shapes: dict) -> dict:
    """world.json from the precise outlines, simplified as before (BORDER_TOL, every shared edge once), without the
    precise source's thousands of skerries: the shapes the gathering cuts zones with then meet the tiles' borders."""
    feats = [f for f in world_geojson["features"] if f["properties"]["iso"] in precise_shapes]
    def big(g):
        parts = shapely.get_parts(g)
        top = max(parts, key=lambda x: x.area)
        return _poly([x for x in parts if x.area >= SKERRY or x is top])
    shapes = shapely.coverage_simplify([big(precise_shapes[f["properties"]["iso"]]) for f in feats], BORDER_TOL)
    out = [{**f, "geometry": geom} for f, s in zip(feats, shapes) if (geom := _geojson(_poly(shapely.make_valid(s)), ND))]
    return {**world_geojson, "features": out}


def precise_fill(shapes: dict, fills_geojson: dict, lines: list | None = None) -> dict:
    """The map's fills at full precision (iso → shape): each country's precise ground, and of its coarse fill (the sea
    beside it, small islands) what no country's precise ground covers — by a land border's end, what the nearer
    precise coast's (`coast_ends`). `lines`: shared_lines(shapes), when already drawn. Pure."""
    shapes = {i: g if g.is_valid else _poly(shapely.make_valid(g)) for i, g in shapes.items()}   # GEOS cuts no self-crossing
    isos = list(shapes)
    tree, out = shapely.STRtree([shapes[i] for i in isos]), {}
    for f in fills_geojson["features"]:
        iso, g = f["properties"]["iso"], shape(f["geometry"])
        g = g if g.is_valid else _poly(shapely.make_valid(g))
        for j in tree.query(g, predicate="intersects"):
            g = shapely.difference(g, shapes[isos[j]])
        out[iso] = _poly(shapely.union(shapes[iso], g) if iso in shapes else g)
    return coast_ends(out, shapes, shared_lines(shapes) if lines is None else lines)


GRID = 1e-9    # ° (~0.1 mm) — snap-rounded overlay: GEOS's plain one returned land outside the sea it was cut by


def _share(cells, sea):
    """What of the cells lies in the sea, snap-rounded (plain, the Voronoi cells by Monaco gave France Monaco's land)."""
    return shapely.intersection(cells, sea, grid_size=GRID)


def union_all(parts) -> shapely.Geometry:
    """shapely.union_all, else (GEOS refused: "unable to assign free hole", "side location conflict") the parts made
    valid and snap-rounded to GRID."""
    try:
        return shapely.union_all(parts)
    except shapely.errors.GEOSException:
        return shapely.union_all([shapely.make_valid(p) for p in parts], grid_size=GRID)


def safe(fn, *geoms):
    """A shapely overlay (difference, intersection …), else on the inputs made valid and snap-rounded to GRID."""
    try:
        return fn(*geoms)
    except shapely.errors.GEOSException:
        return fn(*[shapely.make_valid(g) for g in geoms], grid_size=GRID)


def coast_ends(out: dict, shapes: dict, lines: list) -> dict:
    """Within COAST_R of where two countries' precise borders meet the sea, each spot of the fills' sea (and of the
    coast the precise outlines leave out) to the country of the nearest precise coast: the coarse fills give the sea
    to coast points 5 km apart, and Monaco's reached along France's coast. A spot two such circles share is decided
    once; one the cells cannot place stays whose it was. Pure."""
    isos, keys = list(shapes), list(out)
    ground_tree, fill_tree = shapely.STRtree([shapes[i] for i in isos]), shapely.STRtree([out[k] for k in keys])
    ends = [c for _, _, line in lines for part in shapely.get_parts(line) if not part.is_empty
            for c in shapely.get_coordinates(part)[[0, -1]]]
    r, done, cut, add = COAST_R, [], {}, {}
    for c in (np.unique(np.round(np.array(ends), 6), axis=0) if ends else []):
        disc = shapely.buffer(shapely.Point(c), r, quad_segs=8)
        before = [d for d in done if np.hypot(*(d - c)) < 2 * r]
        if before:
            disc = safe(shapely.difference, disc, union_all([shapely.buffer(shapely.Point(d), r, quad_segs=8) for d in before]))
        frame = (c[0] - 3 * r, c[1] - 3 * r, c[0] + 3 * r, c[1] + 3 * r)    # beyond any spot's nearest coast
        local = {isos[j]: g for j in ground_tree.query(shapely.box(*frame))
                 if not (g := _poly(clip(shapes[isos[j]], *frame))).is_empty}
        if len(local) < 2 or disc.is_empty:
            continue
        held = {keys[j]: g for j in fill_tree.query(disc)
                if not (g := safe(shapely.intersection, clip(out[keys[j]], *frame), disc)).is_empty}
        # snap-rounded (plain, valid inputs at Kyé-Ossi gave the whole disc), polygons only (it refuses a stray point)
        sea = shapely.difference(_poly(union_all(list(held.values()))),
                                 _poly(union_all([*local.values(), *(g for k, g in held.items() if k not in shapes)])), grid_size=GRID)
        if sea.area < 1e-12:
            continue                               # an inland meeting of borders
        pts, who = [], []
        for i, g in local.items():
            p = shapely.get_coordinates(shapely.segmentize(shapely.boundary(g), COAST_STEP))
            p = p[(p[:, 0] > frame[0]) & (p[:, 0] < frame[2]) & (p[:, 1] > frame[1]) & (p[:, 1] < frame[3])]   # not the cut
            pts.append(p)
            who += [i] * len(p)
        pts, who = np.vstack(pts), np.array(who)
        _, inv, n = np.unique(np.round(pts, 7), axis=0, return_inverse=True, return_counts=True)
        coast = n[inv.ravel()] == 1                # a point two countries share is on their land border
        pts, first = np.unique(np.round(pts[coast], 7), axis=0, return_index=True)
        who = who[coast][first]
        if len(set(who)) < 2:
            continue
        done.append(c)
        cells = shapely.make_valid(np.array(shapely.get_parts(
            shapely.voronoi_polygons(shapely.multipoints(pts), extend_to=shapely.box(*frame)))))
        ci, pi = shapely.STRtree(shapely.points(pts)).query(cells, predicate="contains")
        one = np.bincount(ci, minlength=len(cells))[ci] == 1
        ci, owner = ci[one], who[pi[one]]
        placed = []
        for k, g in held.items():
            if (lost := safe(shapely.intersection, g, sea)).area > 0:
                cut.setdefault(k, []).append(lost)
        for i in set(owner):
            mine = _share(union_all(cells[ci[owner == i]]), sea)
            if not mine.is_empty:
                add.setdefault(i, []).append(mine)
                placed.append(mine)
        left = safe(shapely.difference, sea, union_all(placed)) if placed else sea
        for k, g in held.items():                  # a degenerate cell's ground: whose it was
            if not (back := safe(shapely.intersection, g, left)).is_empty:
                add.setdefault(k, []).append(back)
    out = dict(out)
    for k in set(cut) | set(add):
        g = out.get(k, Polygon())
        if k in cut:
            g = safe(shapely.difference, g, union_all(cut[k]))
        if k in add:
            g = union_all([g, *add[k]])
        out[k] = _poly(g)
    return out


PRECISE_FILE = "precise.sqlite"   # in local/geo: every country's precise ground, written by `geo map`


def save_precise(path: Path, shapes: dict) -> None:
    """The countries' precise ground (iso → shape) for the zones to meet the map's borders, replacing the file whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    with contextlib.closing(sqlite3.connect(tmp)) as db:
        db.execute("CREATE TABLE ground (iso TEXT PRIMARY KEY, wkb BLOB)")
        db.executemany("INSERT INTO ground VALUES (?, ?)", [(k, shapely.to_wkb(g)) for k, g in shapes.items()])
        db.commit()
    os.replace(tmp, path)


def load_precise(path: Path, isos=None) -> dict:
    """The precise ground of those countries the file has (iso → shape; every one when isos is None); none without
    the file."""
    isos = None if isos is None else list(isos)
    if not path.is_file() or isos == []:
        return {}
    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        rows = (db.execute("SELECT iso, wkb FROM ground") if isos is None else
                db.execute(f"SELECT iso, wkb FROM ground WHERE iso IN ({','.join('?' * len(isos))})", isos)).fetchall()
    return {k: shapely.from_wkb(b) for k, b in rows}


def land(world_geojson: dict):
    """Every country's shape as one geometry (not coverage_union: Natural Earth's Bir Tawil and Halayib overlap)."""
    return shapely.union_all([shape(f["geometry"]) for f in world_geojson["features"]])


def build_disputed(geojson: dict, land=None, beside: list[dict] | None = None, countries: list | None = None) -> list[dict]:
    """Natural Earth's breakaway and disputed areas as map features: who holds the ground, who claims it — cut to
    `land` (the map's countries) so an area's edge on a border is that border; an island off it kept whole. An area
    that is one of `countries` (shapes), nine tenths each way, is that country's own outline (1:50m's N. Cyprus spilt
    over the UN buffer zone and Dhekelia). Pure.
    `beside` (the curated 1:50m set): read 1:10m's longer list for what that lacks — a claim its note names (the
    South China Sea's islands, Dokdo, Halayib …) or a buffer (Korea's DMZ, each half on its side's soil); not a lease,
    not a whole state listed without a note (Israel, Kosovo), not an area the set already draws."""
    out, have = [], [shape(a["geometry"]) for a in beside or []]
    for f in geojson["features"]:
        p = f["properties"]
        name = (p.get("BRK_NAME") or p.get("NAME") or "").strip("\ufeff ")
        if name in DROP or not f.get("geometry"):
            continue
        note = p.get("NOTE_BRK") or ""
        buffer = p.get("TYPE") == "Overlay" and "buffer" in note
        if beside is not None and (name in {a["name"] for a in beside} or p.get("TYPE") == "Lease"
                                   or (p.get("TYPE") == "Overlay" and not buffer) or not (note or name in FIX)):
            continue
        g = _poly(shapely.make_valid(shape(f["geometry"])))
        if any(shapely.intersection(g, h).area > 0.5 * g.area for h in have if g.area):
            continue
        same = next((c for c in countries or [] if (x := shapely.intersection(g, c).area) > 0.9 * g.area and x > 0.9 * c.area), None)
        cut = same if same is not None else g if land is None else g.intersection(land)
        geom = _geojson(shapely.simplify(cut if not cut.is_empty else g, ZTOL, preserve_topology=True))   # drawn as a zone
        if geom is None:
            continue
        holder, claimants = FIX.get(name) or _note(note, "SELF")
        if buffer:                              # its side's own soil, which that side patrols
            holder, claimants = None, [iso3(p.get("SOVEREIGNT") or "")]
        elif beside is not None and not claimants:
            continue                            # "Claimed by multiple": nobody named
        kind = "buffer" if buffer else "self" if holder == "SELF" else "held" if holder else "contested"
        out.append({"name": name, "kind": kind, "holder": None if holder == "SELF" else holder,
                    "claimants": claimants, "backer": BACKER.get(name), "src": "naturalearth",
                    "superseded_by": "deepstate" if name in SUPERSEDED_BY_DEEPSTATE else None, "geometry": geom})
    return out


def build_claims(geojson: dict) -> dict:
    """Claim lines drawn at sea (Natural Earth's China point of view: the nine-dash line) as map lines. Pure."""
    lines = [shapely.simplify(shape(f["geometry"]), TOL / 4) for f in geojson["features"] if f.get("geometry")]
    return {"type": "FeatureCollection", "source": "Natural Earth 1:10m maritime indicator, China (public domain)",
            "features": [{"type": "Feature", "geometry": _geojson_lines(shapely.union_all(lines), TOL / 4, ND),
                          "properties": {"name": "China's nine-dash line", "by": "CHN"}}] if lines else []}


def disputed() -> list[dict]:
    return json.loads(DISPUTED_JSON.read_text(encoding="utf-8"))
