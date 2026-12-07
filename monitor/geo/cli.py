"""`python -m monitor geo refresh [--force]` — fetch every GEO source that is due (all with --force) and say per
source what came in; `python -m monitor geo trade` — ask UN Comtrade for every reporter now (a run asks
sources.TRADE_ASKS of them; all ~220 take ~30 min at its pace); `python -m monitor geo map` — rebuild the tracked
map files from Natural Earth, drawn with geoBoundaries' precise outlines, and the map's vector tiles (local/geo);
`python -m monitor geo tiles` — only the tiles again, from what the last `geo map` wrote."""
from __future__ import annotations

import json
import sys
import time
import urllib.parse

import shapely
from shapely.geometry import mapping, shape

from monitor.data.files import write_bytes_durable, write_text_atomic
from monitor.geo import model, parse, sources, tiles, world

NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_{}_admin_0_{}.geojson"
NE_ISLANDS = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_minor_islands.geojson"
# geoBoundaries' Comprehensive Global Administrative Zones: every country's full-resolution outline, gap-free (~160 MB,
# kept in local/geo: delete it to fetch it again)
CGAZ = "https://media.githubusercontent.com/media/wmgeolab/geoBoundaries/main/releaseData/CGAZ/geoBoundariesCGAZ_ADM0.gpkg"
CGAZ_FILE = "cgaz_adm0.gpkg"
OSM_COUNTRIES_FILE = "osm_countries.sqlite"      # OpenStreetMap's countries (Overture Maps, ODbL): tools/overture_countries.py
# OpenStreetMap (ODbL) through Overpass: the outlines of world.OSM_UNITS, kept in local/geo (delete it to ask again)
OSM_FILE = "osm_units.json"


def osm_units() -> dict:
    """world.OSM_UNITS' relations from local/geo, else (one missing) asked once (Overpass refuses when busy: three
    tries, 30 s then 60 s apart); none when it never answers — Natural Earth's lines stay."""
    f = sources.GEO_DIR / OSM_FILE
    want = {r for r, _ in world.OSM_UNITS.values()}
    if not f.is_file() or want - set(world.osm_relations(json.loads(f.read_text(encoding="utf-8")))):
        ids = ",".join(str(r) for r in sorted(want))
        q = urllib.parse.quote(f"[out:json][timeout:180];rel(id:{ids});out geom;")
        for wait in (30, 60, None):
            try:
                data = sources._get(sources.OVERPASS + q, timeout=240)
                json.loads(data)
                write_bytes_durable(f, data)
                break
            except (OSError, ValueError) as e:
                print(f"OpenStreetMap: {type(e).__name__}" + (f", again in {wait} s" if wait else ": Natural Earth's lines kept"),
                      file=sys.stderr)
                if wait:
                    time.sleep(wait)
    return world.osm_relations(json.loads(f.read_text(encoding="utf-8"))) if f.is_file() else {}


def osm_countries():
    """OpenStreetMap's land countries (code → shape) as `python -m tools.overture_countries` keeps them in local/geo;
    None without the file (CGAZ's borders then)."""
    f = sources.GEO_DIR / OSM_COUNTRIES_FILE
    if not f.is_file():
        print("OpenStreetMap countries: none kept (python -m tools.overture_countries, which needs pyarrow): CGAZ's borders",
              file=sys.stderr)
        return None
    return world.osm_countries(f)


def build_map() -> None:
    finer = {iso: shapely.union_all([shape(f["geometry"]) for f in json.loads(sources._get(json.loads(sources._get(
        sources.GEOBOUNDARIES.format(iso, 0)))["simplifiedGeometryGeoJSON"], timeout=120))["features"]]) for iso in world.FINER}
    w, table = world.build(world.finer(json.loads(sources._get(NE.format("10m", "countries"), timeout=300)),
                                       {iso: mapping(g) for iso, g in finer.items()}))
    gpkg = sources.GEO_DIR / CGAZ_FILE
    if not gpkg.is_file():
        write_bytes_durable(gpkg, sources._get(CGAZ, timeout=1800))
    units = world.with_osm({f["properties"]["iso"]: shape(f["geometry"]) for f in w["features"]}, osm_units())
    brk = json.loads(sources._get(NE.format("50m", "breakaway_disputed_areas"), timeout=120))
    dsp = json.loads(sources._get(NE.format("10m", "disputed_areas"), timeout=120))
    osm = osm_countries()                                                # OpenStreetMap's borders follow the rivers
    fine = world.precise(units, world.fill_gaps(osm, world.cgaz(gpkg)) if osm else world.cgaz(gpkg),
                         held=world.held_areas(brk, dsp))                # de facto: Natural Earth beyond the line only where it holds
    w = world.coarse(w, fine)
    # the curated 1:50m breakaway set (1:10m's "disputed areas" lists whole countries any claim touches)
    shapes = [shape(f["geometry"]) for f in w["features"]]
    disputed = world.build_disputed(brk, land=world.land(w), countries=shapes)
    disputed += world.build_disputed(dsp, land=world.land(w), beside=disputed)
    claims = world.build_claims(json.loads(sources._get(NE.format("10m", "boundary_lines_maritime_indicator_chn"), timeout=120)))
    write_text_atomic(world.CLAIMS_JSON, json.dumps(claims, separators=(",", ":")))
    write_text_atomic(world.WORLD_JSON, json.dumps(w, separators=(",", ":")))
    write_text_atomic(world.BORDERS_JSON, json.dumps(world.land_borders(w), separators=(",", ":")))
    contested = shapely.buffer(shapely.union_all([shape(a["geometry"]) for a in disputed]), 0.1)   # the Spratlys stay its zone's
    islands = [g for f in json.loads(sources._get(NE_ISLANDS, timeout=120))["features"] if f.get("geometry")
               for g in [shape(f["geometry"])] if not g.intersects(contested)]
    sov = {iso: r.get("sov") or iso for iso, r in table.items()}
    fills = world.land_fill(w, islands, sov)
    write_text_atomic(world.LAND_JSON, json.dumps(fills, separators=(",", ":")))
    write_text_atomic(world.COUNTRIES_JSON, json.dumps(table, indent=0, ensure_ascii=False))
    write_text_atomic(world.DISPUTED_JSON, json.dumps(disputed, separators=(",", ":"), ensure_ascii=False))
    world.save_precise(sources.GEO_DIR / world.PRECISE_FILE, fine)      # the zones meet these borders (model._fit)
    print(f"{len(w['features'])} shapes, {len(table)} countries, {len(disputed)} disputed areas")
    build_tiles(fine, fills)


def build_tiles(fine: dict | None = None, fills: dict | None = None) -> None:
    """The map's vector tiles from the precise ground and the fills (by default what the last `geo map` wrote)."""
    fine = world.load_precise(sources.GEO_DIR / world.PRECISE_FILE) if fine is None else fine
    fills = json.loads(world.LAND_JSON.read_text(encoding="utf-8")) if fills is None else fills
    if not fine:
        raise SystemExit("no precise ground: run `python -m monitor geo map`")
    lines = world.shared_lines(fine)
    exact = world.precise_fill(fine, fills, lines)
    ids = {f["properties"]["iso"]: (f["id"], f["properties"].get("mc")) for f in fills["features"]}
    n = tiles.write(sources.GEO_DIR / tiles.FILE, tiles.pyramid({
        "land": [(tiles.mercator(g), {"iso": iso, "mc": ids[iso][1]}, ids[iso][0]) for iso, g in exact.items() if iso in ids],
        "borders": [(tiles.mercator(line), {"a": a, "b": b}, None) for a, b, line in lines]}))
    print(f"{n} tiles")


def main(argv: list[str]) -> int:
    if argv[:1] == ["map"]:
        build_map()
        return 0
    if argv[:1] == ["tiles"]:
        build_tiles()
        return 0
    if argv[:1] == ["trade"]:
        sources.TRADE_ASKS = None
        sources.fetch("trade", force=True)
        t = parse.trade(sources.path("trade").read_bytes()) if sources.path("trade").exists() else {}
        err = sources.meta().get("trade", {}).get("error")
        print(f"{len(t.get('reporters', {}))} countries reported (mostly {t.get('year')})" + (f" · {err}" if err else ""))
        return 0 if not err else 1
    if argv[:1] != ["refresh"]:
        print(__doc__, file=sys.stderr)
        return 2
    part = model.gather(force="--force" in argv)
    for a in part["audit"]:
        more = f" +{len(a['unmatched']) - 6} more" if len(a["unmatched"]) > 6 else ""
        issue = a["error"] or (f"unmatched: {', '.join(a['unmatched'][:6])}{more}" if a["unmatched"] else "")
        print(f"{a['title']:<30} {a['state']:<8} data to {a['asof'] or '—':<11} {a['records']:>7} records  {issue}")
    return 0 if all(a["state"] in ("OK", "STALE") for a in part["audit"]) else 1
