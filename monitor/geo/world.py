"""The world map the GEO screen draws: Natural Earth 1:10m admin-0 countries (public domain), simplified GeoJSON the
browser's map engine (vendored MapLibre GL) projects (web/app/geo/world.json, tracked: users never build it), plus
the country table every source is matched against (monitor/geo/countries.json, tracked).

`python -m monitor geo map` rebuilds both from Natural Earth's GeoJSON. Simplifying and name matching are pure.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import shapely
from shapely.geometry import MultiPolygon, Polygon, mapping, shape

from monitor import config

WORLD_JSON = config.WEB_DIR / "app" / "geo" / "world.json"
COUNTRIES_JSON = Path(__file__).with_name("countries.json")
TOL = 0.02                                 # simplifying tolerance in degrees (~2 km)
ND = 3                                     # decimals kept (~100 m)


def _poly(g):
    """The polygonal parts of a geometry (make_valid may hand back lines beside them), as one geometry."""
    parts = [x for x in shapely.get_parts(shapely.get_parts(g)) if isinstance(x, Polygon) and x.area > 0]
    return MultiPolygon(parts) if len(parts) != 1 else parts[0]


def _geojson(g) -> dict | None:
    """A geometry rounded to ND decimals as GeoJSON lists (a part that rounds to nothing goes); None when empty."""
    g = shapely.transform(g, lambda a: a.round(ND))
    g = _poly(g if g.is_valid else shapely.make_valid(g))      # a coast that rounding folded onto itself
    if g.is_empty:
        return None
    return json.loads(json.dumps(mapping(g)))


def _geojson_lines(g) -> dict | None:
    """Lines as GeoJSON at the map's precision (ND decimals), simplified like the borders."""
    g = shapely.simplify(shapely.transform(g, lambda a: a.round(ND)), TOL / 4)
    return None if g.is_empty else json.loads(json.dumps(mapping(g)))


def simplify(geometry: dict, tol: float = TOL) -> dict | None:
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


def build(countries_geojson: dict) -> tuple[dict, dict]:
    """(web/app/geo/world.json, monitor/geo/countries.json) from Natural Earth admin-0 countries. Pure. One shape a
    country (Baikonur's lease was a ring inside Kazakhstan, Clipperton a second France); a territory under another
    state (Greenland, Puerto Rico, Hong Kong — not a lease, not an undetermined area) names it (`sov`) and takes its
    map colour."""
    src = [f for f in countries_geojson["features"] if f.get("geometry")]
    # simplified as one coverage: a border two countries share is simplified once, so they never gap or overlap
    shapes = shapely.coverage_simplify([_poly(shapely.make_valid(shape(f["geometry"]))) for f in src], TOL)
    sovs = {f["properties"].get("SOV_A3"): _iso3(f["properties"]) for f in src
            if f["properties"].get("ADMIN") == f["properties"].get("SOVEREIGNT")}
    parts, table = {}, {}
    for f, g in zip(src, shapes):
        p = f["properties"]
        iso = _iso3(p)
        if _geojson(g) is None:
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
    feats = [{"type": "Feature", "id": k, "geometry": _geojson(shapely.union_all([g for g, _, _ in v])),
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
DROP = {"Artsakh"}
SUPERSEDED_BY_DEEPSTATE = {"Crimea", "Donetsk People's Republic", "Luhansk People's Republic"}
BACKER = {"Abkhazia": "RUS", "South Ossetia": "RUS", "Transnistria": "RUS", "N. Cyprus": "TUR"}
# holder, claimants where Natural Earth's note is silent or outdated (Russia annexed both in September 2022)
FIX = {"North Borneo": ("MYS", ["PHL"]), "Donetsk People's Republic": ("RUS", ["UKR"]),
       "Luhansk People's Republic": ("RUS", ["UKR"])}


def _note(note: str, own: str) -> tuple[str | None, list[str]]:
    """'Admin. by India; Claimed by China' → ('IND', ['CHN']); 'Self admin.; Claimed by Georgia' → (own, ['GEO'])."""
    holder, claimants = None, []
    for part in (x.strip() for x in str(note or "").split(";")):
        low = part.lower()
        if low.startswith("self admin"):
            holder = own
        elif low.startswith("admin. by "):
            holder = iso3(part[len("admin. by "):])
        elif low.startswith("claimed by "):
            for name in re.split(r",| and ", part[len("claimed by "):]):
                c = iso3(name.strip().replace("Azer.", "Azerbaijan"))
                if c:
                    claimants.append(c)
    return holder, claimants


def land(world_geojson: dict):
    """Every country's shape as one geometry (they form a coverage: no overlaps to resolve)."""
    return shapely.coverage_union_all([shape(f["geometry"]) for f in world_geojson["features"]])


def build_disputed(geojson: dict, land=None) -> list[dict]:
    """Natural Earth's breakaway and disputed areas as map features: who holds the ground, who claims it — cut to
    `land` (the map's countries) so an area's edge on a border is that border. Pure."""
    out = []
    for f in geojson["features"]:
        p = f["properties"]
        name = p.get("BRK_NAME") or p.get("NAME")
        if name in DROP or not f.get("geometry"):
            continue
        g = _poly(shapely.make_valid(shape(f["geometry"])))
        geom = _geojson(shapely.simplify(g if land is None else g.intersection(land), TOL / 4, preserve_topology=True))
        if geom is None:
            continue
        holder, claimants = FIX.get(name) or _note(p.get("NOTE_BRK"), "SELF")
        kind = "self" if holder == "SELF" else "held" if holder else "contested"
        out.append({"name": name, "kind": kind, "holder": None if holder == "SELF" else holder,
                    "claimants": claimants, "backer": BACKER.get(name), "src": "naturalearth",
                    "superseded_by": "deepstate" if name in SUPERSEDED_BY_DEEPSTATE else None, "geometry": geom})
    return out


def disputed() -> list[dict]:
    return json.loads(DISPUTED_JSON.read_text(encoding="utf-8"))
