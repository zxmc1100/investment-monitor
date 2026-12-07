"""One picture of the world from every source: each country a node (blocs, wars, sanctions, tension), the edges
between them (conflict sides and their backers, shared blocs), the ground held against a claim, the chokepoints
and the macro series — each value carrying the source it came from, so any node can be checked.

`gather` reads geo.sources (fetching what is stale, keeping the last good file on a failure) and is the GEO
screen's daily part; `audit` says per source what came in, how fresh it is and what failed to match.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import struct
import zlib
from datetime import datetime, timezone

import numpy as np
import shapely
from shapely.geometry import Point, mapping, shape

from monitor.data.files import write_text_atomic
from monitor.geo import blocs, control, parse, sources, world

# The parsers each source feeds (a parse error is recorded like a fetch error: the rest still draws)
STEPS = {
    "deepstate": lambda raw: parse.deepstate(raw),
    "ucdp_events": lambda raw: parse.ucdp_events(raw),
    "ucdp_acd": lambda raw: parse.ucdp_acd(raw),
    "ucdp_actors": lambda raw: parse.ucdp_actors(raw),
    "eez": lambda raw: parse.eez(raw),
    "eu_sanctions": lambda raw: parse.eu_sanctions(raw),
    "ofac": lambda raw: parse.ofac(raw),
    "gpr": lambda raw: parse.gpr(raw),
    "gpr_daily": lambda raw: parse.gpr_daily(raw),
    "fred": lambda raw: parse.fred(raw, sources.FRED),
    "wiki_control": lambda raw: control.parse(raw),
    "districts": lambda raw: json.loads(raw),
    "minerals": lambda raw: parse.minerals(raw),
    "trade": lambda raw: parse.trade(raw),
    "us_tariffs": lambda raw: parse.us_tariffs(raw),
    "supply": lambda raw: parse.supply(raw),
    "tpu": lambda raw: parse.tpu(raw),
    "wto_ad": lambda raw: parse.wto_measures(raw),
    "wto_cv": lambda raw: parse.wto_measures(raw),
    "us_retaliation": lambda raw: parse.us_retaliation(raw),
    "bases": lambda raw: parse.bases(raw),
    "atlynx_bases": lambda raw: json.loads(raw),
    "atlynx_zones": lambda raw: json.loads(raw),
    "atlynx_energy": lambda raw: json.loads(raw),
    "atlynx_reach": lambda raw: json.loads(raw),
    "sea": lambda raw: parse.sea(raw),
    "sievcac": lambda raw: parse.sievcac(raw),
    "plants": lambda raw: parse.plants(raw),
    "ports": lambda raw: parse.ports(raw),
    "density": lambda raw: parse.density(raw),
    "flags": lambda raw: json.loads(raw),
    "osm_areas": lambda raw: {str(k): mapping(g) for k, g in world.osm_relations(json.loads(raw)).items()},
}
AREAS_FILE = "areas.geojson"           # the areas' shapes, beside the sources: the map fetches them (/api/geo/areas)
TRADE_FILE = "trade_map.json"          # every reporter's partner shares (1 dp): the map's TRADE view fetches it
CELLS_FILE = "cells.json"              # UCDP's events in 1° cells (the WAR view's circles)
# what /api/geo/<name> serves, and what it answers before the first gather
SERVED = {"areas": (AREAS_FILE, {"type": "FeatureCollection", "features": []}), "cells": (CELLS_FILE, {"cells": [], "names": []}),
          "trade": (TRADE_FILE, {}), "defence": ("defence_map.json", {"by": {}, "eu": []}),
          "bases": ("bases_map.json", {"bases": []}), "sea": ("sea_map.json", {}),
          "reach": ("reach_map.json", {"by": None, "in": None, "rows": [], "groups": {}}),
          "plants": ("plants_map.json", {"fuels": [], "plants": []}), "ports": ("ports_map.json", {"types": [], "ports": []}),
          "density": ("density_map.json", {}), "flags": ("flags_map.json", {}),
          "eez": ("eez_map.json", {"type": "FeatureCollection", "features": []}),
          "energy": ("energy_map.json", {"pipes": {"type": "FeatureCollection", "features": []},
                                         "points": {"type": "FeatureCollection", "features": []}})}
DENSITY_PX = 2048                       # the density picture's side, Web Mercator (the data: ~2,250 cells round)
DENSITY_BLUR = 0.4                      # ° a cell's value is averaged over (its samples are single 500 m cells)
DENSITY_SEEN = 3                        # samples with ships a window needs to be drawn (fewer: a stray ship)
COAST_DEG = 0.5                         # a lane end this near a country's main piece is on its coast
FACTS_FILE = "facts.json"              # per country what the sources state, for screens that only need to read it
LIGHT = ("name", "label", "kind", "holder", "claimants", "backer", "src", "module", "rev", "towns", "edges", "lp", "lps", "hmc", "state", "fc",
         "full", "org")
GREY_KM2 = 25                           # a grey-zone piece this large is named where it lies (Kherson's bank, each front)
CARD = ("name", "label", "kind", "holder", "claimants", "backer", "src", "rev", "towns", "state")   # the payload's: card + TUI


def _parsed(raw: dict[str, bytes | None]) -> tuple[dict, dict]:
    out, errors = {}, {}
    for sid, step in STEPS.items():
        if raw.get(sid) is None:
            continue
        try:
            out[sid] = step(raw[sid])
        except Exception as e:                  # noqa: BLE001 — one bad file never blanks the others
            errors[sid] = f"parse: {type(e).__name__}: {e}"[:200]
    if raw.get("chokepoints") is not None:
        try:
            out["chokepoints"] = parse.chokepoints(raw["chokepoints"], raw.get("transits"))
        except Exception as e:                  # noqa: BLE001
            errors["chokepoints"] = f"parse: {type(e).__name__}: {e}"[:200]
    return out, errors


def areas(p: dict) -> list[dict]:
    """Ground held against a claim: DeepStateMap's daily line where it answers (it replaces Natural Earth's
    Crimea and 2014 Donbas), Natural Earth's (corrected) disputed areas everywhere else."""
    live = p.get("deepstate", {}).get("areas", [])
    out = [{**a, "claimants": [a["claimant"]], "backer": None, "src": "deepstate"} for a in live]
    out += [a for a in world.disputed() if not (live and a.get("superseded_by") == "deepstate")]
    out = [_on_osm(_as_country(_dmz(a)), p.get("osm_areas") or {}) for a in out]
    for title, mod in p.get("wiki_control", {}).items():
        out += [{**f["properties"], "geometry": f["geometry"]} for f in control.zones(title, mod, p.get("districts"))]
    out += [{**f["properties"], "geometry": f["geometry"]} for f in control.presence(p.get("sievcac", {}), p.get("districts"))]
    drawn = shapely.union_all([shapely.make_valid(shape(a["geometry"])) for a in out if a.get("src") == "wikipedia"])
    out += [{**f["properties"], "geometry": f["geometry"]}
            for f in control.ucdp_presence(p.get("ucdp_events", {}), p.get("districts"), drawn)]
    ground = {}
    if p.get("atlynx_zones"):                   # the owner's reference: where it draws a country, ours goes
        theirs, ground = atlynx_zones(p["atlynx_zones"], (sources.meta().get("atlynx_zones", {}).get("fetched") or "")[:10])
        theirs = unstacked(theirs)
        out = redrawn(out, theirs)
        out = [b for a in out for b in [_around(a, ground, theirs) if a.get("src") in OURS else a] if b] + theirs
    out = absorb_slivers(out, ground)
    mc = _map_colours()
    named = {c["name"].lower() for c in world.countries().values()}      # a country's own label says these
    actors = p.get("ucdp_actors") or {}                                    # CPP → Communist Party of the Philippines
    out = [{**a, "state": st, "hmc": mc[st] if st and a.get("kind") == "held" else None,
            "label": label(a.get("name") or a.get("holder") or "", a.get("src")),
            "full": actors.get(a.get("holder") or a.get("name") or "") if not st else None,
            "lp": None if (a.get("name") or "").lower() in named else label_point(a["geometry"]),
            "lps": label_points(a["geometry"], GREY_KM2) if a.get("src") == "deepstate" and a.get("kind") == "contested" else None}
           for a in out for st in [a.get("state") or (a.get("holder") if a.get("holder") in mc else None)]]
    for a in out:
        if a.get("hmc") is None and a.get("kind") not in ("contested", "buffer"):
            a["org"] = org(a)
            if a["org"] != a["label"] and a["org"].startswith("Islamic State"):
                a["full"] = a["org"]            # IS → Islamic State – Khorasan Province on the tip and the card
    return one_label(faction_colours(out))


SNAP = 0.04         # ° — a strip of a country no zone covers, thinner than twice this beside a zone, is that zone's


DMZ = {"Korean Demilitarized Zone (north)": ("PRK", "KOR"), "Korean Demilitarized Zone (south)": ("KOR", "PRK")}
DMZ_KM = 2          # the 1953 Armistice: 2 km each side of the Military Demarcation Line


def _dmz(a: dict) -> dict:
    """Natural Earth's Korean DMZ halves drawn as the Armistice defines them: DMZ_KM on each side of the Military
    Demarcation Line, our border between the two Koreas (its polygons reached into the North in the west and stopped
    short of the line in the east)."""
    sides = DMZ.get(a.get("name"))
    s = control._shapes()
    if sides is None or not set(sides) <= set(s):
        return a
    line = shapely.union_all([l for _, _, l in world.shared_lines({k: s[k] for k in sides})])
    k = np.array([111.32 * math.cos(math.radians(38)), 110.57])         # km a degree at the line's latitude
    band = shapely.transform(shapely.buffer(shapely.transform(line, lambda c: c * k), DMZ_KM), lambda c: c / k)
    return {**a, "geometry": world._geojson(shapely.intersection(band, s[sides[0]])) or a["geometry"]}


def _as_country(a: dict) -> dict:
    """A Natural Earth area named as one of our countries and lying mostly in it (Somaliland, N. Cyprus, Gibraltar) is
    that country's ground: its outline reached past it (Somaliland's to the claim at 49° E, Puntland's ground, and over
    Djibouti's edge) or fell short (1:10m Gibraltar left half the Rock to Spain's colour)."""
    if a.get("src") != "naturalearth":
        return a
    iso = next((k for k, c in world.countries().items() if c.get("name") == a.get("name")), None)
    s = control._shapes()
    if iso not in s:
        return a
    z = shapely.make_valid(shape(a["geometry"]))
    on = {k: shapely.intersection(z, g).area for k, g in s.items() if g.intersects(z)}
    if on and max(on, key=on.get) != iso:
        return a                            # mostly another's ground (Western Sahara, on Morocco's de facto ground)
    return {**a, "geometry": world._geojson(s[iso]) or a["geometry"]}


def _on_osm(a: dict, osm: dict) -> dict:
    """A Natural Earth breakaway with OpenStreetMap's outline (world.OSM_AREAS) where that answered: on its
    claimants' ground (the relation's sea and any slip over a border left out)."""
    rel = world.OSM_AREAS.get(a.get("name"))
    if a.get("src") != "naturalearth" or str(rel) not in osm:
        return a
    shapes = control._shapes()
    home = shapely.union_all([shapes[c] for c in a.get("claimants") or [] if c in shapes])
    g = world._poly(shapely.intersection(shapely.make_valid(shape(osm[str(rel)])), home))
    return a if g.is_empty else {**a, "geometry": world._geojson(g) or a["geometry"]}


def absorb_slivers(out: list[dict], drawn: dict | None = None) -> list[dict]:
    """A zone drawn on its source's own borders stops a hair short of ours: the strip between (a country's colour and
    a double line along the border) goes to the zone it touches most. Only strips thinner than 2 × SNAP, only beside
    an Atlynx zone (Natural Earth's areas share our borders), never most of a country (Cyprus's UN buffer zone is a
    thin country: N. Cyprus took it whole, and Dhekelia), never what Atlynx itself draws there (`drawn`: iso → its
    ground, the state's own included — Mount Lebanon is thin beside Hezbollah's zone) — a country's own thin ground
    elsewhere stays."""
    shapes = control._shapes()
    geoms = [shapely.make_valid(shape(a["geometry"])) for a in out]
    tree = shapely.STRtree(geoms)
    grow: dict[int, list] = {}
    for iso, c in shapes.items():
        near, mine = [], []
        for i in tree.query(c, predicate="intersects"):
            if (g := world._poly(shapely.intersection(geoms[i], c))).area > 1e-9:   # not one only touching its border
                near.append(int(i))
                mine.append(g)
        if not near:
            continue
        zones = shapely.union_all(mine)
        # only near a zone's edge (3 × SNAP: a thick remainder stays thicker than the opening removes)
        rest = shapely.difference(shapely.intersection(c, shapely.buffer(shapely.boundary(zones), 3 * SNAP, quad_segs=2)), zones)
        if (drawn or {}).get(iso) is not None:
            rest = shapely.difference(rest, drawn[iso])
        if rest.is_empty:
            continue
        # square-cornered opening: a convex corner comes back whole (round joins left crumbs at every corner)
        thin = shapely.difference(rest, shapely.buffer(shapely.buffer(rest, -SNAP, join_style="mitre"), SNAP, join_style="mitre"))
        for part in shapely.get_parts(shapely.intersection(thin, rest)):
            if part.area < 1e-6 or part.area > c.area / 2:      # numeric dust / the country itself
                continue
            touch = shapely.buffer(part, SNAP / 8, quad_segs=2)
            k = max(range(len(near)), key=lambda j: shapely.intersection(touch, mine[j]).area)
            if shapely.intersection(touch, mine[k]).area > 0 and out[near[k]].get("src") == "atlynx":
                grow.setdefault(near[k], []).append(part)
    return [a if i not in grow else {**a, "geometry": world._geojson(_union([geoms[i], *grow[i]])) or a["geometry"]}
            for i, a in enumerate(out)]


OURS = ("wikipedia", "sievcac", "ucdp")      # our own drawing of who holds what (not DeepStateMap, not disputes)
SLIVER = 0.02                       # ° — a zone's piece in a country thinner than twice this is where borders differ
SPILL = 0.1                         # ° — a piece beyond its zone's main country is real only thicker than twice this
MEXICO = {"mexico_zone": "contested", "mexico_influence": "presence", "zapatista_zone": "held"}
TYPOS = {"Kaching ": "Kachin ", "Revolutionarmy": "Revolutionary", "demobilsing": "demobilising"}   # in their names


def redrawn(out: list[dict], theirs: list[dict]) -> list[dict]:
    """Natural Earth's disputed areas less those an Atlynx dispute archive redraws (a fifth or more of one under
    theirs: their Kashmir in sectors, Sabah for North Borneo — within ZONE_SEA: their Juan de Nova sits a few km off
    Natural Earth's); self-ruled areas stay."""
    drawn = shapely.buffer(shapely.union_all([shape(t["geometry"]) for t in theirs if "disputes" in t["module"]]), ZONE_SEA, quad_segs=2)
    held = shapely.union_all([shape(t["geometry"]) for t in theirs if t.get("kind") == "held"])
    res = []
    for a in out:
        g = shapely.make_valid(shape(a["geometry"]))
        if a.get("src") != "naturalearth" or a.get("kind") == "self":
            res.append(a)
        elif shapely.intersection(g, drawn).area < 0.2 * g.area:
            rest = shapely.difference(g, held)          # who holds it beats whose it is: RSF's ground in Abyei
            if rest.area >= 0.99 * g.area:
                res.append(a)
            elif not shapely.buffer(rest, -SLIVER).is_empty:
                res.append({**a, "geometry": world._geojson(rest)})
    return res


def unstacked(theirs: list[dict]) -> list[dict]:
    """One state's zones drawn over each other (Eritrea's advance into Afar and its Afar borderland): a later one
    keeps only what the earlier leave, or goes when that is a sliver."""
    seen: dict[str, list] = {}
    out = []
    for t in theirs:
        st = t.get("state") if t.get("kind") == "held" else None
        g = shapely.make_valid(shape(t["geometry"]))
        if st and seen.get(st):
            rest = shapely.difference(g, shapely.union_all(seen[st]))
            if rest.area < 0.99 * g.area:               # cut: what is left, unless a sliver (a whole islet stays whole)
                if shapely.buffer(rest, -SLIVER).is_empty:
                    continue
                t = {**t, "geometry": world._geojson(rest)}
        if st:
            seen.setdefault(st, []).append(g)
        out.append(t)
    return out


def _around(a: dict, ground: dict, theirs: list[dict]) -> dict | None:
    """Our zone beside the Atlynx map's: gone where it draws half a country or more (the whole Sahel, Myanmar …),
    else only what lies outside the zones it draws (Nigeria's south-east, which it leaves alone), when not a sliver."""
    claim = a.get("claimants") or []
    shapes = control._shapes()
    if claim and all(c in ground and c in shapes and ground[c].area >= 0.5 * shapes[c].area for c in claim):
        return None
    drawn = [shape(t["geometry"]) for t in theirs if set(t["claimants"]) & set(claim)]
    if not drawn:
        return a
    g = shapely.difference(shapely.make_valid(shape(a["geometry"])), shapely.union_all(drawn))
    return {**a, "geometry": world._geojson(g)} if not shapely.buffer(g, -SLIVER).is_empty else None


def atlynx_zones(files: dict[str, list[dict]], fetched: str = "") -> tuple[list[dict], dict]:
    """The Atlynx map's zones as ours, each cut by the countries it lies in, that country a piece's claimant. A zone's
    main country = its largest piece; a piece beyond it must be thicker than SPILL (JNIM's in Burkina is; where
    their borders and ours differ is not), any piece thicker than SLIVER. A zone named as its main country is that
    state's own ground: nothing drawn. Else its holder state is its tint code when that is a state other than the
    main country (Israel in southern Syria, Eritrea's advance), else its owner code when that is (Turkey's zone in
    Syria carries Syria's tint; the owner is mostly just the country it lies in) — within 1° of it (their codes reuse
    ISO ones: ISL is their Islamic State, Iceland's code); tinted as its main country = that state's own ground; a
    holder state's piece on its own soil is a border difference. Any other holder is an armed group or a self-ruled
    area; "(shared)" = contested. Mexico's layers: turf wars contested, cartel influence ACTIVE, the Zapatistas
    self-ruled. → (areas, {country: the ground the archives draw there, its own included})."""
    shapes, cs = control._shapes(), world.countries()
    isos = list(shapes)
    tree = shapely.STRtree([shapes[i] for i in isos])
    out, ground = [], {}
    for file, feats in files.items():
        for f in feats:
            pr = f["props"]
            if pr.get("holder") and pr.get("claimant"):     # a dispute archive: who holds it, who claims it — as stated
                out.append({"name": pr.get("WP_Name") or pr.get("name") or pr["holder"], "kind": "held",
                            "holder": pr["holder"], "claimants": [pr["claimant"]], "backer": None,
                            "state": pr["holder"] if pr["holder"] in shapes else None, "src": "atlynx", "module": file,
                            "rev": f"ATLYNX {fetched}".strip(), "geometry": f["geometry"]})
                continue
            whole = shapely.make_valid(shape(f["geometry"]))
            pieces = [(iso, g) for i in tree.query(whole) for iso in [isos[i]]
                      for g in [shapely.intersection(whole, shapes[iso])] if not shapely.buffer(g, -SLIVER).is_empty]
            if not pieces:
                continue
            for iso, g in pieces:
                ground.setdefault(iso, []).append(g)
            main = max(pieces, key=lambda x: x[1].area)[0]
            kind = MEXICO.get(f["layer"], "contested" if "(shared)" in (pr.get("WP_Name") or "") else "held")
            holder = pr.get("WP_Name") or pr.get("Map_Label") or (
                (pr.get("groups") or pr.get("label")) if f["layer"] in MEXICO else None) or (
                "Zapatistas (EZLN)" if f["layer"] == "zapatista_zone" else None)
            for bad, good in TYPOS.items():
                holder = holder and holder.replace(bad, good)
            if not holder or holder.lower() == cs[main]["name"].lower():
                # a state's own ground (Somaliland's too) — drawn beyond it, the state holds that ground (Atlynx's
                # Somalia over Sool and SSC-Khatumo, which Natural Earth gives Somaliland)
                out += [{"name": cs[main]["name"], "kind": "held", "holder": cs[main]["name"], "claimants": [iso],
                         "backer": None, "state": main, "src": "atlynx", "module": file, "rev": f"ATLYNX {fetched}".strip(),
                         "geometry": world._geojson(g)}
                        for iso, g in pieces if holder and iso != main and not shapely.buffer(g, -SPILL).is_empty]
                continue
            tint, owner = pr.get("MapTint_3"), pr.get("GENC_3")
            state = lambda c: c in shapes and c != main and shapely.distance(shapes[c], whole) < 1
            st = tint if state(tint) else owner if state(owner) else None
            if st is None and tint == main:
                continue
            # a zone named only as its holder state ('Israel' in the West Bank) is named by its place ('Area C')
            name = pr.get("Map_Label") if st and holder.lower() == cs[st]["name"].lower() and pr.get("Map_Label") else holder
            for iso, g in pieces:
                if iso == st or (iso != main and shapely.buffer(g, -SPILL).is_empty):
                    continue
                out.append({"name": name, "kind": kind, "holder": holder, "claimants": [iso], "backer": None,
                            "state": st, "src": "atlynx", "module": file, "rev": f"ATLYNX {fetched}".strip(),
                            "geometry": world._geojson(g)})
    return [a for a in out if a["geometry"]], {iso: shapely.union_all(v) for iso, v in ground.items()}


FACTIONS = 10
FACTION_NEAR = 0.5                      # ° within which two armed groups' colours must differ


# Islamic State's provinces are separate groups: Atlynx names each; UCDP calls them all "IS" → the one in that country
IS_BRANCH = {"islamic state in greater sahara": "Islamic State – Sahel Province",
             "islamic state – west africa province": "Islamic State – West Africa Province",
             "islamic state mozambique": "Islamic State – Mozambique Province",
             "islamic state in somalia": "Islamic State – Somalia Province"}
IS_WHERE = {"AFG": "Khorasan", "PAK": "Khorasan", "PHL": "East Asia", "IDN": "East Asia", "MOZ": "Mozambique",
            "MLI": "Sahel", "BFA": "Sahel", "NER": "Sahel", "NGA": "West Africa", "TCD": "West Africa", "CMR": "West Africa",
            "SOM": "Somalia", "COD": "Central Africa", "UGA": "Central Africa"}     # elsewhere (Iraq, Syria …): its core
# shortcut: Niger's UCDP "IS" all go to the Sahel Province (Tillabéri); Diffa's are West Africa's — split by place if it matters


def org(a: dict) -> str:
    """The organisation an area's group belongs to: an Islamic State province is its own (Sahel ≠ West Africa ≠
    Khorasan); UCDP's "IS" joins the province of its country; any other group its own name."""
    n = (a.get("holder") or a.get("name") or "").strip()
    if n.lower() in IS_BRANCH:
        return IS_BRANCH[n.lower()]
    if n in ("IS", "Islamic State"):
        where = IS_WHERE.get((a.get("claimants") or [""])[0])
        return f"Islamic State – {where} Province" if where else "Islamic State"
    return n


def one_label(found: list[dict]) -> list[dict]:
    """A group's pieces that touch (a zone cut by a border) are named once, on the largest; one far off keeps its name."""
    by: dict[str, list] = {}
    for a in found:
        if a.get("fc") is not None and a.get("lp") and a.get("geometry"):
            by.setdefault(org(a).lower(), []).append(a)
    for parts in by.values():
        seen: list = []
        for a, g in sorted(((a, shapely.make_valid(shape(a["geometry"]))) for a in parts), key=lambda x: -x[1].area):
            if any(g.distance(k) < 0.01 for k in seen):
                a["lp"] = None
            seen.append(g)
    return found


def faction_colours(found: list[dict]) -> list[dict]:
    """Each armed group's / self-ruled area's colour (`fc`, of the map's FACTIONS): one name one colour, all its pieces
    on every map (a zone cut by a border stays one colour); two holders of one map never one colour, nor two that lie
    within FACTION_NEAR° of each other whatever their maps (Sudan's RSF and Libya's Tobruk government meet at the
    border triangle) — the larger keeps its own."""
    groups: dict[str, list] = {}
    for a in sorted(found, key=lambda a: -(a.get("towns") or 0)):
        if a.get("hmc") is None and a.get("kind") not in ("contested", "buffer"):
            groups.setdefault(org(a).lower(), []).append(a)
    taken: dict[str, set] = {}
    placed: list[tuple] = []                    # (shape, its bounds grown by FACTION_NEAR, colour)
    for key, members in groups.items():         # the largest piece's order
        i = zlib.crc32(key.encode()) % FACTIONS
        maps = {m.get("module") or m.get("src") or "" for m in members}
        used = set().union(*(taken.setdefault(m, set()) for m in maps))
        gs = [shape(m["geometry"]) for m in members if m.get("geometry")]
        near = set()
        for g in gs:
            x0, y0, x1, y1 = g.bounds
            near |= {c for s, (u0, v0, u1, v1), c in placed
                     if u0 <= x1 and x0 <= u1 and v0 <= y1 and y0 <= v1 and s.distance(g) < FACTION_NEAR}
        order = [(i + k) % FACTIONS for k in range(FACTIONS)]     # a neighbour's colour never; its map's, if it must
        i = next((c for c in order if c not in used | near), next((c for c in order if c not in near), i))
        for m in maps:
            taken[m].add(i)
        for g in gs:
            x0, y0, x1, y1 = g.bounds
            placed.append((g, (x0 - FACTION_NEAR, y0 - FACTION_NEAR, x1 + FACTION_NEAR, y1 + FACTION_NEAR), i))
        for m in members:
            m["fc"] = i
    return found


def _map_colours() -> dict:
    """{iso: its map colour index}: ground a state holds is painted in that state's colour."""
    return {f["properties"]["iso"]: f["properties"]["mc"]
            for f in json.loads(world.WORLD_JSON.read_text(encoding="utf-8"))["features"]}


def fronts(found: list[dict]) -> list[dict]:
    """Where ground a state holds meets the rest of its claimant (the front, the line of control): that stretch of
    the zone's edge, its claim line elsewhere. [{holder, claimant, geometry}] (Multi)LineStrings."""
    shapes = control._shapes()
    zones: dict[str, list] = {}
    for a in found:
        for c in a.get("claimants") or []:
            zones.setdefault(c, []).append(shape(a["geometry"]))
    rest = {c: shapes[c].difference(shapely.union_all(z)) for c, z in zones.items() if c in shapes}
    out = []
    for a in found:
        if a.get("hmc") is None:
            continue
        for c in a.get("claimants") or []:
            if c not in rest or c == a["state"]:
                continue
            g = shape(a["geometry"]).boundary.intersection(rest[c].buffer(0.01))
            parts = [x for x in shapely.get_parts(g) if x.geom_type == "LineString" and x.length > 0.05]
            geom = world._geojson_lines(shapely.multilinestrings(parts)) if parts else None
            if geom:
                out.append({"holder": a["state"], "claimant": c, "geometry": geom})
    return out


def label_point(geometry: dict) -> list | None:
    """Where the map writes an area's name: inside its largest piece (once, not on every sliver)."""
    g = shape(geometry)
    if g.is_empty:
        return None
    big = max(shapely.get_parts(g), key=lambda x: x.area)
    p = big.representative_point()
    return [round(p.x, 2), round(p.y, 2)]


def label_points(geometry: dict, km2: float) -> list:
    """A name for each piece of at least `km2` (a grey zone along several fronts is named on each)."""
    g = shape(geometry)
    return [[round(p.x, 2), round(p.y, 2)] for q in shapely.get_parts(g)
            if q.area * 111 ** 2 * math.cos(math.radians(q.centroid.y)) >= km2 for p in [q.representative_point()]]


def label(name: str, src: str | None = None) -> str:
    """An area's name as the map writes it: its first clause, the common name a parenthesis gives, no allies.
    'Ansarullah (Houthis) and allies' → 'Houthis'; 'Sunni jihadists, including al-Qaeda (AQAP), …' → 'Sunni jihadists'.
    UCDP's parenthesis names a place, not the group: 'Kuluna (Kinshasa)' → 'Kuluna'."""
    if src == "atlynx":                         # their names are already the map's: whole ('SLM (Al-Nur)')
        return re.sub(r"\s*\(shared\)", "", name).strip()
    s = re.split(r"[,;]", name)[0]
    if src != "ucdp" and (m := re.search(r"\(([A-Z][^)]{1,24})\)", s)):
        return m.group(1)
    s = re.sub(r"\s*\([^)]*\)", "", s)
    s = re.sub(r"\s+and (allies|allied\b.*)$", "", s).strip()
    if len(s) > 28:                             # 'Former SDF now part of …' → 'Former SDF'; 'X and Y' → 'X'
        s = re.split(r"\s+(?:now|and)\s+", s)[0]
    return s


ZONE_SEA = 0.05     # an area's fill reaches this far into the sea beside it (degrees): the map's water makes its coast


def _union(parts: list):
    """The parts as one shape; GEOS's noding trips on near-touching edges now and then: then on a 1e-6° grid, and
    failing that the first part as it was (one zone's edge never fails the whole map)."""
    try:
        return shapely.union_all(parts)
    except shapely.errors.GEOSException:
        try:
            return shapely.union_all([shapely.make_valid(p) for p in parts], grid_size=1e-6)
        except shapely.errors.GEOSException:
            return parts[0]


FIT = 0.01         # ° — a zone's edge this near its country's precise border is that border (zones are drawn coarser)


def seaward(geometries: list[dict], free: list[bool] | None = None) -> list[dict]:
    """Each area fitted to the countries' precise ground (`_fit`, when `geo map` left it), with the sea within
    ZONE_SEA of it, so the base map's water, drawn over it, makes its coast rather than Natural Earth's (a zone ending
    at a coarse coast left a rim of its country's colour)."""
    coarse = control._shapes()
    keys = list(coarse)
    tree = shapely.STRtree([coarse[k] for k in keys])
    zs = [shapely.make_valid(shape(g)) for g in geometries]
    near = {i: [keys[j] for j in tree.query(shapely.buffer(z, ZONE_SEA, quad_segs=2), predicate="intersects")]
            for i, z in enumerate(zs)}
    fine = world.load_precise(sources.GEO_DIR / world.PRECISE_FILE, {k for v in near.values() for k in v})
    zs = _fit(zs, coarse, fine, free or [False] * len(zs))
    land = {**coarse, **fine}
    out = []
    for i, (g, z) in enumerate(zip(geometries, zs)):
        around = shapely.buffer(z, ZONE_SEA, quad_segs=2)
        b = around.bounds
        try:
            ground = shapely.union_all([world.clip(land[k], *b) for k in near[i]])
            sea = shapely.intersection(shapely.difference(around, ground), _nearer(z, shapely.difference(ground, z)))
        except shapely.errors.GEOSException:
            out.append(world._geojson(z) or g)
            continue
        out.append(world._geojson(_union([z, sea])) or g)
    return out


def _nearer(z, other, steps: int = 10):
    """Within ZONE_SEA of z, what lies nearer z than other (to ZONE_SEA / steps): its sea, not that off its country's
    other coast (the Dahieh's reached Beirut's port)."""
    r = ZONE_SEA / steps
    z, other = shapely.simplify(z, r / 5), shapely.simplify(other, r / 5)     # precise coasts: 10 buffers took minutes
    return shapely.union_all([shapely.difference(shapely.buffer(z, s * r, quad_segs=2), shapely.buffer(other, s * r, quad_segs=2))
                              for s in range(1, steps + 1)])


def _fit(zs: list, coarse: dict, fine: dict, free: list[bool]) -> list:
    """Each zone on the precise ground: in each country it lies in (more than a strip of it, by the coarse shapes),
    what of it lies on that country's precise ground; a strip of that ground no zone covers, thinner than 2 × FIT
    (between a zone and the border, or two zones), to the zone it touches most — never most of a country. A strip in
    a country it only grazes is that country's (N. Cyprus drawn over Dhekelia). A zone stays in its main country (its
    largest piece: Atlynx draws on its own borders, the Houthis' zone went 140 km² into Saudi Arabia) unless `free` (a
    dispute drawn across countries: Western Sahara). Its part on no coarse country (an island, the sea) stays."""
    out, mine = [], {}                      # mine: iso → [(zone index, its piece there)]
    keys = list(coarse)
    tree = shapely.STRtree([coarse[k] for k in keys])
    for i, z in enumerate(zs):
        pieces = []
        on = [keys[j] for j in tree.query(z, predicate="intersects")]
        inside = {k: shapely.intersection(coarse[k], z) for k in on}
        homes = [k for k in on if inside[k].area > 1e-9                     # else only grazing it: the borders differ
                 and not shapely.buffer(inside[k], -FIT, join_style="mitre").is_empty]
        if homes and not free[i]:
            homes = [max(homes, key=lambda k: inside[k].area)]
        for k in homes:
            part = inside[k]
            if k in fine:
                b = shapely.buffer(z, 3 * FIT, quad_segs=2).bounds
                part = world._poly(shapely.intersection(world.clip(fine[k], *b), z))
            if not part.is_empty:
                pieces.append(part)
                mine.setdefault(k, []).append((i, part))
        if not homes:
            out.append(z)
            continue
        ground = [coarse[k] for k in on] + [fine[k] for k in on if k in fine and k not in homes]
        off = world._poly(shapely.difference(z, shapely.union_all(ground)))      # on no country: an island, the sea
        out.append(_union([*pieces, off]))
    grow: dict[int, list] = {}
    for k, held in mine.items():
        if k not in fine:
            continue
        if k not in fine:
            continue
        zones = shapely.union_all([p for _, p in held])
        band = shapely.buffer(shapely.boundary(zones), 3 * FIT, quad_segs=2)
        rest = shapely.difference(shapely.intersection(world.clip(fine[k], *band.bounds), band), zones)
        if rest.is_empty:
            continue
        thin = shapely.difference(rest, shapely.buffer(shapely.buffer(rest, -FIT, join_style="mitre"), FIT, join_style="mitre"))
        for part in shapely.get_parts(shapely.intersection(thin, rest)):
            if part.area < 1e-9 or part.area > coarse[k].area / 2:
                continue
            touch = shapely.buffer(part, FIT / 8, quad_segs=2)
            i, p = max(held, key=lambda h: shapely.intersection(touch, h[1]).area)
            if shapely.intersection(touch, p).area > 0:
                grow.setdefault(i, []).append(part)
    return [z if i not in grow else _union([z, *grow[i]]) for i, z in enumerate(out)]


def exclusive(found: list[dict], geometries: list[dict]) -> list[dict | None]:
    """Every point of the map one area's: the smaller area keeps ground two share (a shared zone inside a group's,
    Crimea inside DeepStateMap's occupied ground, Islamic State inside Puntland), ACTIVE ground (cases, not a line
    held) gives way to any drawn holding. 190 pairs overlapped, their outlines crossing."""
    gs = [shapely.make_valid(shape(g)) if g else shapely.Polygon() for g in geometries]
    order = sorted(range(len(gs)), key=lambda i: (found[i].get("kind") == "presence", gs[i].area))
    tree, placed, out = shapely.STRtree(gs), set(), [None] * len(gs)
    for i in order:
        near = [gs[j] for j in tree.query(gs[i], predicate="intersects") if j in placed]
        g = world._poly(shapely.difference(gs[i], shapely.union_all(near))) if near else gs[i]
        out[i] = world._geojson(g) if not g.is_empty else None
        placed.add(i)
    return out


def _kept_on(lp: list | None, g: dict) -> list | None:
    """The name's spot, moved inside what is left of the area when the cuts took it (else a name over another's)."""
    return lp if lp is None or shape(g).contains(Point(lp)) else label_point(g)


def write_areas(found: list[dict]) -> str:
    """The areas' shapes to local/geo/areas.geojson (when changed); their version for the map's URL."""
    free = [a.get("src") == "naturalearth" for a in found]          # Natural Earth's disputes: drawn across countries
    text = json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {**{k: a.get(k) for k in LIGHT}, "lp": _kept_on(a.get("lp"), g)}, "geometry": g}
        for a, g in zip(found, exclusive(found, seaward([a["geometry"] for a in found], free))) if g] + [
        {"type": "Feature", "properties": {"kind": "front", "holder": f["holder"], "claimant": f["claimant"]},
         "geometry": f["geometry"]} for f in fronts(found)]},
        separators=(",", ":"), ensure_ascii=False)
    return _write(AREAS_FILE, text)


def energy(nodes: dict, e: dict) -> None:
    """Per country, what runs through it: operating oil and gas pipelines (`pipes` [oil, gas]), LNG terminals
    operating (`lng` [export, import])."""
    for x in e.get("pipes", []):
        for iso in set(x.get("cc") or []) if x.get("s") == "op" and x.get("f") in ("o", "g") else ():
            if iso in nodes:
                nodes[iso].setdefault("pipes", [0, 0])[0 if x["f"] == "o" else 1] += 1
    for t in e.get("lng", []):
        if t.get("s") == "op" and t.get("t") in ("e", "i") and t.get("cc") in nodes:
            nodes[t["cc"]].setdefault("lng", [0, 0])[0 if t["t"] == "e" else 1] += 1


def write_eez(p: dict) -> str:
    """eez_map.json: the sea borders, simplified like the land's lines, {k, t, a, b} each (parse.eez)."""
    feats = []
    for x in p.get("eez") or []:
        g = world._geojson_lines(shape(x["geometry"])) if x.get("geometry") else None
        if g:
            feats.append({"type": "Feature", "geometry": g, "properties": {k: x[k] for k in ("k", "t", "a", "b") if x.get(k)}})
    return _write(SERVED["eez"][0], json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":"), ensure_ascii=False))


def write_energy(p: dict) -> str:
    """energy_map.json: the pipelines (lines, their facts as properties) and the terminals (points)."""
    e = p.get("atlynx_energy") or {}
    feat = lambda g, props: {"type": "Feature", "geometry": g, "properties": {k: v for k, v in props.items() if v not in (None, "", [])}}
    pipes = [feat(x["geometry"], {**{k: x.get(k) for k in parse.PIPE_KEYS}, "cc": " ".join(x.get("cc") or []),
                                  "ow": (x.get("ow") or "")[:160]}) for x in e.get("pipes", [])]
    points = [feat({"type": "Point", "coordinates": t["at"]}, {"k": "lng", **{k: t.get(k) for k in ("n", "t", "s", "cc", "mt")},
                                                              "ow": (t.get("ow") or "")[:160]}) for t in e.get("lng", [])]
    points += [feat({"type": "Point", "coordinates": t["at"]}, {"k": "oil", **{k: t.get(k) for k in ("n", "c", "s", "h")}})
               for t in e.get("oil", [])]
    fc = lambda fs: {"type": "FeatureCollection", "features": fs}
    return _write(SERVED["energy"][0], json.dumps({"pipes": fc(pipes), "points": fc(points)}, separators=(",", ":"), ensure_ascii=False))


def _write(name: str, text: str) -> str:
    f = sources.GEO_DIR / name
    if not f.is_file() or f.read_text(encoding="utf-8") != text:
        write_text_atomic(f, text)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def write_cells(p: dict) -> str:
    """UCDP's events by 1° cell → local/geo/cells.json {cells: [[lon, lat, deaths, events, name index]], names:
    [the conflict with most deaths in a cell]}; its version for the map's URL."""
    names, idx, out = [], {}, []
    for c in p.get("ucdp_events", {}).get("cells", []):
        i = idx.setdefault(c["top"], len(idx))
        if i == len(names):
            names.append(c["top"])
        out.append([c["lon"], c["lat"], c["deaths"], c["events"], i])
    return _write(CELLS_FILE, json.dumps({"cells": out, "names": names}, separators=(",", ":"), ensure_ascii=False))


def write_trade(p: dict) -> str:
    """Each reporter's partner shares at the map's precision (1 dp; a share that rounds to 0.0 is left out) to
    local/geo/trade_map.json — {iso: {y, x: {partner: %}, m: {…}}}; its version for the map's URL."""
    text = json.dumps({iso: {"y": r["year"], **{k: {q: round(s, 1) for q, s in r[k].items() if round(s, 1) > 0}
                                                for k in ("x", "m")}}
                       for iso, r in p.get("trade", {}).get("reporters", {}).items()}, separators=(",", ":"))
    return _write(TRADE_FILE, text)


def defence(p: dict) -> dict:
    """WTO anti-dumping + countervailing measures each member imposed on each exporter since 1995, summed per pair;
    the EU as one member ("EU", imposer and exporter alike)."""
    by: dict[str, dict[str, int]] = {}
    for sid in ("wto_ad", "wto_cv"):
        for imp, row in p.get(sid, {}).get("by", {}).items():
            for exp, n in row.items():
                by.setdefault(imp, {})[exp] = by.get(imp, {}).get(exp, 0) + n
    return by


def write_defence(p: dict) -> str:
    """The pairs for the map's TRADE WAR view → local/geo/defence_map.json; its version for the map's URL."""
    text = json.dumps({"by": defence(p), "eu": list(blocs.BLOCS["EU"][2])}, separators=(",", ":"))
    return _write(SERVED["defence"][0], text)


def bases(p: dict) -> list[dict]:
    """Foreign bases: the Atlynx map's when it answered (the owner's reference), else Wikipedia's list."""
    if p.get("atlynx_bases"):
        return atlynx_bases(p["atlynx_bases"])
    return wiki_bases(p)


def atlynx_bases(rows: list[dict]) -> list[dict]:
    """The Atlynx map's bases in force (a former or withdrawn one left out), each with its operator's flag; a host it
    names that is no country of ours (Abkhazia, Kurdistan, Réunion …, or none) → the country whose ground holds it."""
    shapes, cs, out = control._shapes(), world.countries(), []
    tree, isos = shapely.STRtree(list(shapes.values())), list(shapes)
    for r in rows:
        if r.get("former") or re.search(r"\bwithdrawn\b", r.get("status") or "", re.I):
            continue
        host, at = r.get("host"), Point(r["lon"], r["lat"])
        if host not in cs or host in shapes and shapely.distance(at, shapes[host]) > 1:     # Wake Island: USA → UMI
            i = tree.query_nearest(at, max_distance=0.1)
            host = isos[int(i[0])] if len(i) else host
        out.append({"op": r["op"], "host": host, "name": r["name"], "lon": r["lon"], "lat": r["lat"], "note": r.get("fn"),
                    "staff": r.get("soldiers"), "opened": r.get("opened"),
                    "partners": [x for x in r.get("partners") or [] if x not in (r["op"], host)],
                    "o2": cs.get(r["op"], {}).get("iso2") or ("@" if r["op"] in sources.ORG_FLAGS else "") + r["op"]})   # @UN … flags; else letters
    return out


def wiki_bases(p: dict) -> list[dict]:
    """Foreign bases where Wikipedia's list places them: a place inside (or within ~10 km of) its host, one marker per
    operator a ~5 km spot (a base and its town are one)."""
    shapes, out, seen = control._shapes(), [], set()
    for b in p.get("bases", {}).get("bases", []):
        h = shapes.get(b["host"])
        if h is None or shapely.distance(h, Point(b["lon"], b["lat"])) > 0.1:
            continue
        spot = (b["op"], round(b["lon"] / 0.05), round(b["lat"] / 0.05))
        if spot not in seen:
            seen.add(spot)
            out.append({**b, "o2": world.countries().get(b["op"], {}).get("iso2")})   # its flag
    return out


def reach(r: dict, zones: dict, found: list[dict]) -> dict:
    """Atlynx's reach (`parse.atlynx_reach`) on our map: each code one of our countries, else the group drawn where an
    Atlynx zone carries that MapTint_3 (keyed as the map keys a group: its org) — what nothing draws reaches nothing.
    {inf: {state: [[kind, [targets]]]}, ties: [[a, b, kind]]}."""
    cs = world.countries()
    named: dict[str, set] = {}
    for feats in zones.values():
        for f in feats:
            if (c := f["props"].get("MapTint_3")) and (n := f["props"].get("WP_Name")):
                for bad, good in TYPOS.items():
                    n = n.replace(bad, good)
                named.setdefault(c, set()).add(n)
    drawn = {a.get("holder"): a.get("org") or a.get("holder") for a in found}
    def keys(code):
        return [code] if code in cs else sorted({drawn[n] for n in named.get(code, ()) if n in drawn})
    inf: dict[str, list] = {}
    for st, kind, codes in r.get("inf", []):
        got = [k for c in codes for k in keys(c)]
        if st in cs and got:
            inf.setdefault(st, []).append([kind, got])
    ties = [[a, b, kind] for x, y, kind in r.get("ties", []) for a in keys(x)[:1] for b in keys(y)[:1]]
    return {"inf": inf, "ties": ties}


def site_counts(sites: dict, groups: dict) -> dict:
    """The militia sites per group (its short name, most sites first), on the state backing them and the one they stand in."""
    n: dict[str, int] = {}
    for row in sites.get("rows", []):
        for g in row[4]:
            n[g] = n.get(g, 0) + 1
    rows = [[groups.get(g, [g])[0], k] for g, k in sorted(n.items(), key=lambda x: (-x[1], x[0]))]
    return {iso: rows for iso in (sites.get("by"), sites.get("in")) if iso and rows}


def write_reach(p: dict) -> str:
    """The militia sites for the map → local/geo/reach_map.json; its version for the map's URL."""
    r = p.get("atlynx_reach") or {}
    return _write(SERVED["reach"][0], json.dumps({**(r.get("sites") or SERVED["reach"][1]), "groups": r.get("groups", {})},
                                                 separators=(",", ":"), ensure_ascii=False))


def write_bases(found: list[dict]) -> str:
    """The bases for the map → local/geo/bases_map.json; its version for the map's URL."""
    return _write(SERVED["bases"][0], json.dumps({"bases": found}, separators=(",", ":"), ensure_ascii=False))


def write_sea(p: dict) -> str:
    """The lanes for TRADE's lines → local/geo/sea_map.json, with per country the lane ends on the coast of its main
    piece (an overseas island is not where it ships from; landlocked: the three nearest) and its land neighbours (trade
    with them goes overland); its version for the map's URL."""
    g = p.get("sea")
    if not g or not g.get("nodes"):
        return ""
    shapes, pts = control._shapes(), shapely.points(g["nodes"])
    near, isos = shapely.STRtree(pts), list(shapes)
    coast, land = {}, shapely.STRtree([shapes[i] for i in isos])
    for iso, s in shapes.items():
        main = max(shapely.get_parts(s), key=lambda q: q.area)
        at = near.query(main, predicate="dwithin", distance=COAST_DEG)
        coast[iso] = sorted(int(i) for i in (at if len(at) else shapely.distance(main, pts).argsort()[:3]))
    adj = {iso: sorted(isos[int(j)] for j in land.query(shapes[iso], predicate="dwithin", distance=0.05) if isos[int(j)] != iso)
           for iso in isos}
    return _write(SERVED["sea"][0], json.dumps({**g, "coast": coast, "adj": {k: v for k, v in adj.items() if v}},
                                               separators=(",", ":")))


def _png(rgba: np.ndarray) -> bytes:
    """An RGBA picture (rows × cols × 4, uint8) as PNG bytes (stdlib zlib)."""
    h, w, _ = rgba.shape
    chunk = lambda t, b: struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))
    rows = np.concatenate([np.zeros((h, 1), np.uint8), rgba.reshape(h, w * 4)], axis=1).tobytes()
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def _box(a: np.ndarray, r: int) -> np.ndarray:
    """Mean over a (2r+1)² window, zeros beyond the edges (cumulative sums, both axes)."""
    for ax in (0, 1):
        c = np.cumsum(np.pad(a, [(r + 1, r) if i == ax else (0, 0) for i in (0, 1)]), axis=ax, dtype=np.float64)
        a = (np.take(c, range(2 * r + 1, c.shape[ax]), axis=ax) - np.take(c, range(0, c.shape[ax] - 2 * r - 1), axis=ax))
    return a / (2 * r + 1) ** 2


def density_picture(d: dict, px: int = DENSITY_PX) -> np.ndarray:
    """The density grid as a Web Mercator picture of the world (±85.05°): log of the count averaged over DENSITY_BLUR°
    (a cell is one sample of the 500 m data, so alone it is noise — 60 % of a busy sea's samples are empty), drawn where
    DENSITY_SEEN samples of the window saw ships, faint to white (the busiest lanes). Pure."""
    g, (ox, oy), res = d["grid"], d["origin"], d["res"]
    r = round(DENSITY_BLUR / res / 2)
    seen = np.isfinite(g) & (g > 1)
    g = np.where(_box(seen.astype(np.float32), r) * (2 * r + 1) ** 2 >= min(DENSITY_SEEN, (2 * r + 1) ** 2) - 1e-6,
                 _box(np.where(seen, np.log10(np.where(seen, g, 1)), 0), r), 0)
    lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (np.arange(px) + 0.5) / px))))
    lon = -180 + (np.arange(px) + 0.5) * 360 / px
    r, c = np.floor((oy - lat) / res).astype(int), np.floor((lon - ox) / res).astype(int)
    ok_r, ok_c = (r >= 0) & (r < g.shape[0]), (c >= 0) & (c < g.shape[1])
    v = np.zeros((px, px), np.float32)
    v[np.ix_(ok_r, ok_c)] = g[np.ix_(r[ok_r], c[ok_c])]
    have = v > 0
    out = np.zeros((px, px, 4), np.uint8)
    if not have.any():
        return out
    lo, hi = v[have].min(), np.percentile(v[have], 99.7)
    t = np.clip((v[have] - lo) / max(hi - lo, 1e-9), 0, 1)
    t = 0.08 + 0.92 * t                                         # the quietest drawn sea still shows
    out[have] = np.stack([40 + 215 * t ** 2, 150 + 105 * t, 190 + 65 * t, 255 * t ** 0.6], axis=1).astype(np.uint8)
    return out


def write_density(p: dict) -> str:
    """The density picture for SHIPPING → local/geo/density_map.json (a PNG data URL); its version for the map's URL."""
    d = p.get("density")
    if not d or "grid" not in d:
        return ""
    png = base64.b64encode(_png(density_picture(d))).decode()
    return _write(SERVED["density"][0], json.dumps({"png": f"data:image/png;base64,{png}", "res": d["res"]}))


def network(p: dict) -> dict[str, dict]:
    """Every country a node; what each source says about it, under that source's id."""
    acd = p.get("ucdp_acd", {}).get("conflicts", [])
    by = defence(p)
    nodes = {}
    for iso, c in world.countries().items():
        n = {"name": c["name"], "region": c.get("region"), "align": blocs.align(iso), "blocs": blocs.of(iso)}
        if (g := p.get("gpr", {}).get(iso)) is not None:
            n["gpr"] = {k: g[k] for k in ("now", "pct", "avg12", "month")}
        if (w := p.get("ucdp_events", {}).get("countries", {}).get(iso)) is not None:
            n["war"] = w
        mine = [c for c in acd if iso in c["where"] or iso in c["a"] or iso in c["b"]]
        backing = [c for c in acd if iso in c["a_backers"] + c["b_backers"] and not _force(c, iso)]
        force = [len(bk) for c in mine for side, bk in ((c["a"], c["a_backers"]), (c["b"], c["b_backers"])) if iso in side and len(bk) > FORCE]
        if force:
            n["force"] = max(force)              # a multinational force on its side: how many states
        if mine:
            n["conflicts"] = [c["id"] for c in mine]
            n["war_level"] = max(c["intensity"] for c in mine)
        if backing:
            n["backs"] = [c["id"] for c in backing]
        mins = [(name, by[iso][1], rank) for name, m in p.get("minerals", {}).get("minerals", {}).items()
                for rank, by in [(list(m["by"]).index(iso) + 1 if iso in m["by"] else 0, m["by"])] if rank]
        if mins:
            n["minerals"] = sorted(mins, key=lambda x: -x[1])        # (mineral, world share %, producer rank)
        # the EU's blocking statute is filed under the country whose laws it shields EU firms from (the US): its one
        # measure type, "Protection against ...", says it restricts nothing there
        s = [r for r in p.get("eu_sanctions", {}).get("countries", {}).get(iso, [])
             if not r["measures"] or not all(m.startswith("Protection against") for m in r["measures"])]
        if s:
            n["sanctions"] = [r["name"] for r in s]
            n["measures"] = sorted({m for r in s for m in r["measures"]})
        if (t := p.get("trade", {}).get("reporters", {}).get(iso)):
            n["trade"] = {"year": t["year"], "x_total": t["x_total"], "m_total": t["m_total"],
                          "x": list(t["x"].items())[:3], "m": list(t["m"].items())[:3]}   # its top markets / suppliers
        if (tar := p.get("us_tariffs", {}).get("countries", {}).get(iso)):
            adds, flats = [t["add"] for t in tar if t["add"] is not None], [t["flat"] for t in tar if t["flat"] is not None]
            # the schedule keeps superseded and future-dated headings beside the ones in force: their range, no "rate"
            n["tariffs"] = {"n": len(tar), "add": [min(adds), max(adds)] if adds else None,
                            "flat": [min(flats), max(flats)] if flats else None}
        if (pts := [x for x in p.get("ports", {}).get("ports", []) if x[4] == iso][:3]):
            n["ports"] = [[x[3], x[2]] for x in pts]     # its three busiest (vessels PortWatch counted)
        if (cap := p.get("plants", {}).get("by", {}).get(iso)):
            total = sum(cap.values())       # MW by fuel, every plant WRI lists (data to 2019)
            n["power"] = {"mw": total, "fossil": round(100 * sum(v for f, v in cap.items() if f in parse.FOSSIL) / total, 1),
                          "by": list(cap.items())[:4]}
        sup = [(g["label"], share, rank + 1) for g in p.get("supply", {}).get("goods", {}).values()
               for rank, (who, share) in enumerate(g["x"]) if who == iso]
        if sup:                              # (good, share of reporters' exports %, exporter rank), best rank first
            n["supply"] = sorted(sup, key=lambda x: (x[2], -x[1]))
        eu = iso in blocs.BLOCS["EU"][2]
        on = sorted(((imp, row.get(iso, 0) + (row.get("EU", 0) if eu else 0)) for imp, row in by.items()
                     if imp != iso and not (eu and imp == "EU")), key=lambda x: -x[1])
        on = [x for x in on if x[1]]
        mine = by.get("EU" if eu else iso, {})
        if on or mine:                       # measures on its goods (incl. EU-wide ones on an EU member) and its own
            n["defence"] = {"on": sum(v for _, v in on), "who": on[:3], "by": sum(mine.values()),
                            "at": sorted(mine.items(), key=lambda x: -x[1])[:3], "as_eu": eu and bool(mine)}
        if (ret := [m for m in p.get("us_retaliation", {}).get("measures", []) if m["iso"] == iso]):
            n["retaliation"] = [{k: m[k] for k in ("action", "rates", "since", "state", "note")} for m in ret]
        if (us := p.get("ofac", {}).get("countries", {}).get(iso)):
            n["us"] = sorted(us.items(), key=lambda x: (-x[1], x[0]))     # (OFAC program, entries listed under it)
        nodes[iso] = n
    return nodes


FORCE = 5      # more states backing one side than this: a multinational force (a UN or AU mission, a coalition)


def _force(c: dict, iso: str) -> bool:
    """Is `iso` one of a multinational force's states in conflict `c`, rather than a backer of its own?"""
    return any(iso in bk and len(bk) > FORCE for bk in (c["a_backers"], c["b_backers"]))


def edges(p: dict) -> list[dict]:
    """Country-to-country links the sources state: opposing sides of an armed conflict, and a backer to the side
    it backs. (Shared blocs are in each node's `blocs`.)"""
    out = []
    for c in p.get("ucdp_acd", {}).get("conflicts", []):
        for a in c["a"]:
            out += [{"a": a, "b": b, "kind": "war", "conflict": c["id"], "intensity": c["intensity"]} for b in c["b"]]
        for side, backers in ((c["a"], c["a_backers"]), (c["b"], c["b_backers"])):
            for x in backers if len(backers) <= FORCE else ():     # a force's states: on the card, not as lines
                out += [{"a": x, "b": s, "kind": "backs", "conflict": c["id"]} for s in (side or c["where"][:1])]
    return out


def audit(p: dict, errors: dict) -> list[dict]:
    """Per source: when it was fetched, the date its data runs to, how many records, what failed to match."""
    m = sources.meta()
    asof = {"deepstate": p.get("deepstate", {}).get("asof"), "ucdp_events": p.get("ucdp_events", {}).get("last"),
            "ucdp_acd": str(p.get("ucdp_acd", {}).get("year") or "") or None,
            "eu_sanctions": p.get("eu_sanctions", {}).get("last"),
            "ofac": (m.get("ofac", {}).get("fetched") or "")[:10] or None,         # the list is today's when asked
            "gpr": (p.get("gpr", {}).get("WORLD") or {}).get("month"),
            "gpr_daily": (p.get("gpr_daily", {}).get("x") or [None])[-1],
            "transits": p.get("chokepoints", {}).get("last"),
            "fred": max((s["day"] for s in p.get("fred", {}).values()), default=None),
            "minerals": str(p.get("minerals", {}).get("year") or "") or None,
            "trade": str(p.get("trade", {}).get("year") or "") or None,
            "us_tariffs": (m.get("us_tariffs", {}).get("fetched") or "")[:10] or None,   # the schedule when asked
            "supply": str(p.get("supply", {}).get("year") or "") or None,
            "tpu": p.get("tpu", {}).get("month"),
            "wto_ad": ((p.get("wto_ad", {}).get("period") or [None, None])[1]),
            "wto_cv": ((p.get("wto_cv", {}).get("period") or [None, None])[1]),
            "us_retaliation": (m.get("us_retaliation", {}).get("fetched") or "")[:10] or None,
            "wiki_control": min((m["rev"][:10] for m in p.get("wiki_control", {}).values() if m.get("rev")), default=None),
            "districts": min((str(d["year"]) for d in p.get("districts", {}).values() if d.get("year")), default=None),
            "bases": p.get("bases", {}).get("asof"), "atlynx_bases": (m.get("atlynx_bases", {}).get("fetched") or "")[:10] or None,
            "atlynx_zones": (m.get("atlynx_zones", {}).get("fetched") or "")[:10] or None,
            "atlynx_reach": (m.get("atlynx_reach", {}).get("fetched") or "")[:10] or None,
            "osm_areas": (m.get("osm_areas", {}).get("fetched") or "")[:10] or None,
            "atlynx_energy": (p.get("atlynx_energy") or {}).get("month"),
            "sievcac": p.get("sievcac", {}).get("latest"),
            "plants": "2019", "density": "2021"}                              # frozen datasets: the year they end
    count = {"deepstate": len(p.get("deepstate", {}).get("areas", [])),
             "ucdp_events": sum(c["events"] for c in p.get("ucdp_events", {}).get("countries", {}).values()),
             "ucdp_acd": len(p.get("ucdp_acd", {}).get("conflicts", [])),
             "eu_sanctions": sum(len(v) for v in p.get("eu_sanctions", {}).get("countries", {}).values()),
             "ofac": p.get("ofac", {}).get("entries", 0),
             "gpr": len(p.get("gpr", {})), "gpr_daily": len(p.get("gpr_daily", {}).get("x", [])),
             "chokepoints": len(p.get("chokepoints", {}).get("chokepoints", [])),
             "transits": sum(len(c["weekly"]) for c in p.get("chokepoints", {}).get("chokepoints", [])),
             "fred": len(p.get("fred", {})),
             "minerals": len(p.get("minerals", {}).get("minerals", {})),
             "trade": len(p.get("trade", {}).get("reporters", {})),
             "us_tariffs": p.get("us_tariffs", {}).get("lines", 0),
             "supply": len(p.get("supply", {}).get("goods", {})), "tpu": len(p.get("tpu", {}).get("series", [])),
             "wto_ad": sum(sum(r.values()) for r in p.get("wto_ad", {}).get("by", {}).values()),
             "wto_cv": sum(sum(r.values()) for r in p.get("wto_cv", {}).get("by", {}).values()),
             "us_retaliation": len(p.get("us_retaliation", {}).get("measures", [])),
             "wiki_control": sum(len(m["marks"]) for m in p.get("wiki_control", {}).values()),
             "districts": sum(len(d["shapes"]) for d in p.get("districts", {}).values()),
             "bases": len(p.get("bases", {}).get("bases", [])), "sea": len(p.get("sea", {}).get("edges", [])),
             "sievcac": len(p.get("sievcac", {}).get("cases", [])), "plants": len(p.get("plants", {}).get("plants", [])),
             "ports": len(p.get("ports", {}).get("ports", [])), "flags": len(p.get("flags", {})), "atlynx_bases": len(p.get("atlynx_bases") or []),
             "atlynx_zones": sum(len(v) for v in (p.get("atlynx_zones") or {}).values()),
             "atlynx_reach": len((p.get("atlynx_reach") or {}).get("inf", [])) + len(((p.get("atlynx_reach") or {}).get("sites") or {}).get("rows", [])),
             "atlynx_energy": len((p.get("atlynx_energy") or {}).get("pipes", [])),
             "ucdp_actors": len(p.get("ucdp_actors") or {}), "eez": len(p.get("eez") or []),
             "osm_areas": len(p.get("osm_areas") or {}),
             "density": int(np.isfinite(p["density"]["grid"]).sum()) if "grid" in p.get("density", {}) else 0}
    out = []
    for sid, s in sources.SOURCES.items():
        rec = m.get(sid, {})
        err = errors.get(sid) or (rec.get("error") if rec.get("error_at", "") > rec.get("fetched", "") else None)
        unmatched = p.get(sid, {}).get("unmatched", []) if isinstance(p.get(sid), dict) else []
        if sid == "wiki_control":               # per module: the mark files its legend does not name
            tally: dict[str, int] = {}
            for m in p.get(sid, {}).values():
                for f, n in m["unmatched"].items():
                    tally[f] = tally.get(f, 0) + n
            unmatched = [f"{f} ×{n}" for f, n in sorted(tally.items(), key=lambda x: -x[1])]
        state = "MISSING" if not count.get(sid) else "STALE" if err else "OK"   # STALE: the last good file
        out.append({"id": sid, "title": s.title, "what": s.what, "url": s.url, "licence": s.licence,
                    "state": state, "fetched": rec.get("fetched"), "asof": asof.get(sid),
                    "records": count.get(sid, 0), "unmatched": unmatched, "error": err})
    return out


def country_facts(nodes: dict, found: list[dict], asof: dict, acd: list[dict] = (),
                  fought: dict[int, list[str]] | None = None) -> dict:
    """{iso: facts} — only what a source states, each with that source's date; no score, no threshold:
    war = UCDP/PRIO intensity of armed conflict ON its territory (1 = 25-999 battle deaths a year, 2 = 1000+) —
    ACD's location of an interstate conflict is its parties' countries (US + UK vs Yemen over the Red Sea lists both),
    so where this year's georeferenced events of that conflict happened (`fought`, conflict id → countries) decides;
    a conflict without events this year keeps ACD's location. abroad = where it fights as a side elsewhere.
    deaths = UCDP candidate events this
    year, sanctions = EU regimes naming the country, us_sanctions = OFAC programs placed on it, gpr_pct = its GPR against its own history, contested = areas
    inside or claimed by it held by another, top_minerals = minerals where it is the world's #1 producer,
    us_tariffs = the US tariff schedule's chapter 99 headings naming it (count, + % range, flat % range),
    supply = each critical good it exports: (good, share of what reporters export %, its rank among them),
    trade_defence = WTO anti-dumping + countervailing measures on its goods since 1995 (on, top-3 who) and its own
    (by, top-3 at; an EU member's are the EU's), retaliation = its tariffs against US actions as ITA lists them,
    exports_to / imports_from = its three largest partners, % of its goods trade (UN Comtrade, its latest year)."""
    held: dict[str, list[str]] = {}
    for a in found:
        for iso in a.get("claimants") or []:
            held.setdefault(iso, []).append(a.get("holder") or a.get("name") or "")
    out = {}
    for iso, n in nodes.items():
        ground = {c["id"]: (fought or {}).get(c["id"]) or c["where"] for c in acd}
        home = [c["intensity"] for c in acd if iso in c["where"] and iso in ground[c["id"]]]
        away = {w for c in acd if (iso in c["a"] or iso in c["b"]) and iso not in ground[c["id"]]
                for w in ground[c["id"]]}
        f = {"war": max(home) if home else None, "abroad": sorted(away), "deaths": (n.get("war") or {}).get("deaths"),
             "sanctions": n.get("sanctions") or [], "us_sanctions": [t for t, _ in n.get("us", [])], "gpr_pct": (n.get("gpr") or {}).get("pct"),
             "contested": sorted(set(held.get(iso, []))),
             "top_minerals": [m for m, _, r in n.get("minerals", []) if r == 1],
             "us_tariffs": n.get("tariffs"), "exports_to": (n.get("trade") or {}).get("x", []),
             "supply": n.get("supply", []), "trade_defence": n.get("defence"),
             "retaliation": n.get("retaliation", []), "imports_from": (n.get("trade") or {}).get("m", [])}
        if any(v not in (None, []) for v in f.values()):
            out[iso] = f
    return {"asof": asof, "countries": out}


def facts() -> dict:
    """The last gathered country facts (local/geo/facts.json); empty before the first gather."""
    f = sources.GEO_DIR / FACTS_FILE
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"asof": {}, "countries": {}}


def gather(*, force: bool = False) -> dict:
    """The GEO screen's daily part (picklable)."""
    raw = sources.fetch_all(force=force)
    p, errors = _parsed(raw)
    found, based = areas(p), bases(p)
    nodes, checked = network(p), audit(p, errors)
    for b in based:        # per country: whose bases it hosts, how many it runs beyond its mainland, shares in
        if b["op"] not in (b["host"], world.countries().get(b["host"], {}).get("sov")):   # Denmark's in Greenland: its own
            hosts = nodes.get(b["host"], {}).setdefault("bases_in", {})
            hosts[b["op"]] = hosts.get(b["op"], 0) + 1
        if b["op"] in nodes:
            nodes[b["op"]]["bases_out"] = nodes[b["op"]].get("bases_out", 0) + 1
        for x in b.get("partners") or []:
            if x in nodes:
                nodes[x]["bases_shared"] = nodes[x].get("bases_shared", 0) + 1
    energy(nodes, p.get("atlynx_energy") or {})
    rr = p.get("atlynx_reach") or {}
    for iso, rows in site_counts(rr.get("sites") or {}, rr.get("groups") or {}).items():
        nodes[iso]["sites"] = rows
    stated = country_facts(nodes, found, {a["id"]: a["asof"] for a in checked}, p.get("ucdp_acd", {}).get("conflicts", []),
                           {c["id"]: c["countries"] for c in p.get("ucdp_events", {}).get("conflicts", [])})
    for iso, f in stated["countries"].items():   # war ON its soil (war_level also counts fighting abroad)
        if f["war"]:
            nodes[iso]["war_home"] = f["war"]
    write_text_atomic(sources.GEO_DIR / FACTS_FILE, json.dumps(stated, ensure_ascii=False))
    return {"asof": datetime.now(timezone.utc).isoformat(timespec="seconds"), "nodes": nodes, "edges": edges(p),
            "areas": [{k: a.get(k) for k in CARD} for a in found], "areas_v": write_areas(found), "acd": p.get("ucdp_acd", {}), "events": p.get("ucdp_events", {}),
            "chokepoints": p.get("chokepoints", {}), "fred": p.get("fred", {}), "gpr": p.get("gpr", {}),
            "gpr_daily": p.get("gpr_daily", {}), "sanctions": p.get("eu_sanctions", {}),
            "minerals": p.get("minerals", {}), "trade_v": write_trade(p), "cells_v": write_cells(p),
            "defence_v": write_defence(p), "bases_v": write_bases(based), "reach": reach(rr, p.get("atlynx_zones") or {}, found), "reach_v": write_reach(p), "sea_v": write_sea(p), "density_v": write_density(p), "energy_v": write_energy(p), "eez_v": write_eez(p), "flags_v": _write(SERVED["flags"][0], json.dumps(
                {k: f"data:image/png;base64,{v}" for k, v in sorted(p.get("flags", {}).items())}, separators=(",", ":"))), "ports_v": _write(SERVED["ports"][0], json.dumps(p.get("ports") or SERVED["ports"][1],
                separators=(",", ":"), ensure_ascii=False)), "plants_v": _write(SERVED["plants"][0], json.dumps(
                {k: p.get("plants", {}).get(k, []) for k in ("fuels", "plants")}, separators=(",", ":"), ensure_ascii=False)), "defence_period": (p.get("wto_ad", {}).get("period") or [None, None]),
            "supply": p.get("supply", {}), "tpu": p.get("tpu", {}),
            "audit": checked}
