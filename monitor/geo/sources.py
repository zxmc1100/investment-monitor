"""Every source the GEO screen reads, with its licence and how often it changes, and the one network call.

Each source is fetched as raw bytes into local/geo/<id>.<ext> (never tracked) and kept: a failed or refused
ask keeps the last good file and records the error, so the map never blanks. `_get` is the one network call
(tests replace it): a plain client that says what it is — a source that refuses it is shown FAILED, never
worked around. Parsing is geo.parse's (pure).
"""
from __future__ import annotations

import base64
import json
import math
import re
import ssl
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
import urllib.request
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlencode

import certifi
import shapely

from monitor import config
from monitor.data.files import write_bytes_durable, write_text_atomic

# Mozilla's roots (certifi): some Pythons' own store lacks the Sectigo R46 root OFAC's chain ends in — verified, never off
TLS = ssl.create_default_context(cafile=certifi.where())
GEO_DIR = config.LOCAL_DIR / "geo"
UA = "investment-monitor/1.0 (local research tool)"
PORTWATCH = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services"
UCDP_DOWNLOADS = "https://ucdp.uu.se/downloads/"
PORTWATCH_DAYS = 400                       # a year back and its same weeks a year before
COMTRADE = "https://comtradeapi.un.org"
TRADE_ASKS: int | None = 12                # reporters asked per run; None = every one (`geo trade`)
TRADE_PACE_S = 6                           # between asks: the keyless preview answers 429 to a faster client
# Supply chains: the goods asked of Comtrade, every reporter at once (HS heading / subheading → our short label)
GOODS = {
    "8542": "Chips (integrated circuits)", "8486": "Chipmaking machines", "8541": "Semiconductors & solar cells",
    "850760": "Lithium-ion batteries", "283691": "Lithium carbonate", "2846": "Rare-earth compounds",
    "2603": "Copper ore", "7403": "Refined copper", "2601": "Iron ore", "2709": "Crude oil",
    "2711": "Natural gas & LNG", "284420": "Enriched uranium", "3004": "Medicines", "8703": "Cars",
    "8802": "Aircraft & spacecraft", "8517": "Phones & network gear", "1001": "Wheat", "31": "Fertilisers",
}
# FRED series (keyless CSV): what moves every market, then the strain gauges
FRED = {
    "DGS10": "US 10Y YIELD", "DGS2": "US 2Y YIELD", "T10Y2Y": "US 10Y − 2Y", "DFF": "FED FUNDS",
    "BAMLH0A0HYM2": "US HIGH-YIELD SPREAD", "VIXCLS": "VIX", "DTWEXBGS": "DOLLAR (BROAD)",
    "DEXUSEU": "USD PER EUR", "DCOILBRENTEU": "BRENT $/BBL", "DHHNGSP": "US NAT GAS $/MMBTU",
    "T10YIE": "US 10Y BREAKEVEN", "STLFSI4": "FIN. STRESS (STL)", "USEPUINDXD": "US POLICY UNCERTAINTY",
    "GEPUCURRENT": "GLOBAL POLICY UNCERTAINTY", "PCOPPUSDM": "COPPER $/T",
}


def _get(url: str, timeout: float = 60) -> bytes:
    """The one network call: GET, raise OSError on anything but 200 (urllib's HTTPError and URLError are OSErrors)."""
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout,
                                context=TLS) as r:
        if r.status != 200:
            raise OSError(f"HTTP {r.status} from {url.split('?')[0]}")
        return r.read()


def _comtrade() -> bytes:
    """Each country's goods exports and imports by partner country, the latest year it reported (last year, else the
    one before): UN Comtrade's public preview, no key, one ask per reporter (both flows × every partner < its 500
    rows). Never-asked reporters first, then the longest unasked, TRADE_ASKS a run; the others kept from the last
    file. A refused ask stops the run (what came is kept). Values in US$, partner codes as Comtrade gives them."""
    p = GEO_DIR / "trade.json"
    old = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    partners = old.get("partners") or {
        str(r["PartnerCode"]): r.get("PartnerCodeIsoAlpha3")
        for r in json.loads(_get(f"{COMTRADE}/files/v1/app/reference/partnerAreas.json"))["results"]}
    reps = {r["reporterCodeIsoAlpha3"]: r["reporterCode"]
            for r in json.loads(_get(f"{COMTRADE}/files/v1/app/reference/Reporters.json"))["results"]
            if not r.get("isGroup") and not r.get("entryExpiredDate") and r.get("reporterCodeIsoAlpha3")}
    have = dict(old.get("reporters") or {})
    order = sorted(reps, key=lambda iso: ((have.get(iso) or {}).get("asked") or "", iso))
    year, today = datetime.now(timezone.utc).year, datetime.now(timezone.utc).date().isoformat()
    asked = 0
    for iso in order[:TRADE_ASKS] if TRADE_ASKS is not None else order:
        try:
            for y in (year - 1, year - 2):
                q = (f"{COMTRADE}/public/v1/preview/C/A/HS?reporterCode={reps[iso]}&period={y}&flowCode=X,M"
                     "&cmdCode=TOTAL&customsCode=C00&motCode=0&partner2Code=0")
                rows = json.loads(_get(q, 120)).get("data") or []
                time.sleep(TRADE_PACE_S)
                if rows:
                    break
        except (OSError, ValueError):
            if not asked:
                raise
            break
        flows = {"X": {}, "M": {}}
        for r in rows:
            if r.get("flowCode") in flows and r.get("primaryValue"):
                flows[r["flowCode"]][str(r["partnerCode"])] = r["primaryValue"]
        have[iso] = {"asked": today, "year": y if rows else None, **flows}
        asked += 1
    return json.dumps({"partners": partners, "reporters": have}).encode()


def _supply() -> bytes:
    """Who exports and who imports each of GOODS, every reporter in one ask a good (US$, partner = the world), the
    year before last for every good (the latest year most countries have reported). Paced like _comtrade; a refused
    ask stops the run and the goods not asked keep the last file's answer for that year."""
    p = GEO_DIR / "supply.json"
    year = datetime.now(timezone.utc).year - 2
    old = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    have = dict(old.get("goods") or {}) if old.get("year") == year else {}
    reps = {str(r["reporterCode"]): r["reporterCodeIsoAlpha3"]
            for r in json.loads(_get(f"{COMTRADE}/files/v1/app/reference/Reporters.json"))["results"]
            if not r.get("isGroup") and r.get("reporterCodeIsoAlpha3")}
    asked, today = 0, datetime.now(timezone.utc).date().isoformat()
    for hs in sorted(GOODS, key=lambda h: ((have.get(h) or {}).get("asked") or "", h)):
        time.sleep(TRADE_PACE_S if asked else 0)
        q = (f"{COMTRADE}/public/v1/preview/C/A/HS?period={year}&flowCode=X,M&cmdCode={hs}&partnerCode=0"
             "&customsCode=C00&motCode=0&partner2Code=0")
        try:
            j = json.loads(_get(q, 120))
        except (OSError, ValueError):
            if not asked:
                raise
            break
        flows: dict = {"X": {}, "M": {}}
        for r in j.get("data") or []:
            iso = reps.get(str(r.get("reporterCode")))
            if iso and r.get("flowCode") in flows and r.get("primaryValue"):
                flows[r["flowCode"]][iso] = r["primaryValue"]
        have[hs] = {"label": GOODS[hs], "asked": today, "partial": (j.get("count") or 0) > len(j.get("data") or []),
                    **flows}
        asked += 1
    return json.dumps({"year": year, "goods": {h: g for h, g in have.items() if h in GOODS}}).encode()


def _portwatch_daily() -> bytes:
    since = (datetime.now(timezone.utc).date() - timedelta(days=PORTWATCH_DAYS)).isoformat()
    rows, offset = [], 0
    while True:
        q = {"where": f"date >= DATE '{since}'", "outFields": "date,portid,portname,n_total,n_tanker,n_container,"
             "n_dry_bulk,capacity", "orderByFields": "date,portid", "resultOffset": offset,
             "resultRecordCount": 10000, "f": "json"}
        j = json.loads(_get(f"{PORTWATCH}/Daily_Chokepoints_Data/FeatureServer/0/query?{urlencode(q)}"))
        if "error" in j:
            raise OSError(f"PortWatch: {j['error'].get('message')}")
        page = [f["attributes"] for f in j.get("features", [])]
        rows += page
        if not j.get("exceededTransferLimit") or not page:
            return json.dumps(rows).encode()
        offset += len(page)


def _portwatch_points() -> bytes:
    q = {"where": "1=1", "outFields": "portid,portname,lat,lon,vessel_count_total,vessel_count_tanker,"
         "vessel_count_container,industry_top1,industry_top2,industry_top3", "f": "json"}
    j = json.loads(_get(f"{PORTWATCH}/PortWatch_chokepoints_database/FeatureServer/0/query?{urlencode(q)}"))
    if "error" in j:
        raise OSError(f"PortWatch: {j['error'].get('message')}")
    return json.dumps([f["attributes"] for f in j["features"]]).encode()


def _portwatch_ports() -> bytes:
    """Every port PortWatch lists (~2,100), a thousand an ask."""
    out, fields = [], ("portname,ISO3,lat,lon,vessel_count_total,vessel_count_container,vessel_count_dry_bulk,"
                       "vessel_count_general_cargo,vessel_count_RoRo,vessel_count_tanker,industry_top1,industry_top2,"
                       "share_country_maritime_import,share_country_maritime_export")
    while True:
        q = {"where": "1=1", "outFields": fields, "returnGeometry": "false", "orderByFields": "ObjectId",
             "resultOffset": len(out), "resultRecordCount": 1000, "f": "json"}
        j = json.loads(_get(f"{PORTWATCH}/PortWatch_ports_database/FeatureServer/0/query?{urlencode(q)}"))
        if "error" in j:
            raise OSError(f"PortWatch: {j['error'].get('message')}")
        out += [f["attributes"] for f in j["features"]]
        if not j.get("exceededTransferLimit") or not j["features"]:
            return json.dumps(out).encode()
        time.sleep(1)


EEZ_WFS = "https://geo.vliz.be/geoserver/MarineRegions/wfs"


def _eez() -> bytes:
    """Marine Regions' maritime boundaries (~2,350 lines: EEZ borders, 200 NM limits, baselines), 500 an ask."""
    out = []
    while True:
        q = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": "MarineRegions:eez_boundaries",
             "outputFormat": "application/json", "count": 500, "startIndex": len(out), "sortBy": "line_id"}
        feats = json.loads(_get(f"{EEZ_WFS}?{urlencode(q)}")).get("features") or []
        out += feats
        if len(feats) < 500:
            return json.dumps({"type": "FeatureCollection", "features": out}).encode()
        time.sleep(1)


SHIP_DENSITY = ("https://tiledimageservices.arcgis.com/P3ePLMYs2RVChkJx/arcgis/rest/services/"
                "Global_Ship_Density_Commercial/ImageServer")
DENSITY_LEVEL = 4                         # its 0.08° level: ~160 tiles of 256 × 256 cover the world; each cell is ONE
                                          # sample of the 500 m data (nearest), not a sum — hence the smoothing


def _density() -> bytes:
    """The World Bank / IMF commercial ship density (AIS positions 2015–2021, Esri's tiled copy): the raw tiles of
    DENSITY_LEVEL (Esri LERC2, decoded by `lerc`), where each lies."""
    info = json.loads(_get(f"{SHIP_DENSITY}?f=json"))
    t, ext = info["tileInfo"], info["extent"]
    res = next(lod["resolution"] for lod in t["lods"] if lod["level"] == DENSITY_LEVEL)
    span = res * t["rows"]
    tiles = {}
    for r in range(math.ceil((t["origin"]["y"] - ext["ymin"]) / span)):
        for c in range(math.ceil((ext["xmax"] - t["origin"]["x"]) / span)):
            try:
                tiles[f"{r},{c}"] = base64.b64encode(_get(f"{SHIP_DENSITY}/tile/{DENSITY_LEVEL}/{r}/{c}")).decode()
            except HTTPError as e:
                if e.code != 404:               # 404: open land, nothing sails there
                    raise
            time.sleep(0.3)
    return json.dumps({"origin": [t["origin"]["x"], t["origin"]["y"]], "res": res, "size": t["rows"],
                       "tiles": tiles}).encode()


WIKIDATA = "https://query.wikidata.org/sparql?"
COMMONS = "https://commons.wikimedia.org/w/api.php?"
ORG_FLAGS = {"UN": "Q1065", "NATO": "Q7184", "EU": "Q458", "AU": "Q7159"}   # Wikidata items of bodies with bases
FLAG_PX = 60                            # a flag's width as Commons renders it (its height: the flag's own proportions)


def _flags() -> bytes:
    """Every country's flag as Wikidata states it (P41, the current one; dissolved states left out), by ISO 3166
    alpha-2, rendered by Wikimedia Commons FLAG_PX wide at the flag's own proportions: {alpha-2: base64 PNG}."""
    q = "SELECT ?iso ?flag WHERE { ?c wdt:P297 ?iso; wdt:P41 ?flag. FILTER NOT EXISTS { ?c wdt:P576 [] } } ORDER BY ?iso ?flag"
    files: dict[str, str] = {}
    for r in json.loads(_get(WIKIDATA + urlencode({"query": q, "format": "json"})))["results"]["bindings"]:
        files.setdefault(r["iso"]["value"].upper(), "File:" + unquote(r["flag"]["value"].rsplit("/", 1)[1]))
    orgs = " ".join(f'("{k}" wd:{q})' for k, q in ORG_FLAGS.items())      # bodies that run bases too
    for r in json.loads(_get(WIKIDATA + urlencode({"query": f"SELECT ?iso ?flag WHERE {{ VALUES (?iso ?c) {{ {orgs} }} "
                                                            "?c wdt:P41 ?flag }", "format": "json"})))["results"]["bindings"]:
        files.setdefault("@" + r["iso"]["value"], "File:" + unquote(r["flag"]["value"].rsplit("/", 1)[1]))   # @AU ≠ Australia's AU
    names, thumbs = list(files.items()), {}
    for i in range(0, len(names), 50):                  # 50 titles an ask
        chunk = dict(names[i:i + 50])
        ans = json.loads(_get(COMMONS + urlencode({"action": "query", "format": "json", "prop": "imageinfo",
                                                   "iiprop": "url", "iiurlwidth": FLAG_PX,
                                                   "titles": "|".join(chunk.values())})))["query"]
        norm = {n["from"]: n["to"] for n in ans.get("normalized", [])}
        url = {pg["title"]: pg["imageinfo"][0].get("thumburl") for pg in ans["pages"].values() if pg.get("imageinfo")}
        for iso, title in chunk.items():
            if u := url.get(norm.get(title, title)):
                thumbs[iso] = u.split("?")[0]
        time.sleep(0.3)
    out = {}
    for iso, u in thumbs.items():
        out[iso] = base64.b64encode(_get(u)).decode()
        time.sleep(0.1)
    return json.dumps(out).encode()


ATLYNX = "https://atlynxmaps.com"


ATLYNX_ROOT = "https://tiles.atlynxmaps.com/"
ATLYNX_TILES = ATLYNX_ROOT + "Custom%20Borders/"
OVERPASS = "https://overpass-api.de/api/interpreter?data="     # OpenStreetMap's query service (keyless)
ATLYNX_DISPUTES = ("world_disputes_v3", "himalaya_disputes", "caucasus_disputes",   # when its config names none
                   "Custom Borders/ethiopia_eritrea_disputes_oct2026_v3")
ATLYNX_ZONES = ("sahel_polygons_oct2026",                 # when its config names none (as of 2026-12-06) "mexico_nov2026", "congo_polygons_sep2026", "sudan_polygons_nov2026",
                "ethiopia_eritrea_polygons_oct2026_v3", "ME_polygons11NOV2026b", "yemen_nov2026b", "myanmar_polygons",
                "somalia_polygons", "libya_polygons_oct2026", "CAR_polygons", "haiti_polygons_oct2026",
                "colombia_groups_oct2026", "mozambique_ism_oct2026", "ambazonia_nov2026", "npa_nov2026", "papua_nov2026")
ZONE_Z = 9                      # the zoom read: a unit ~19 m (measured on Beirut: ≤ 24 m off zoom 12, a few seconds a file)
ZONE_KEYS = ("holder", "claimant", "WP_Name", "MapTint_3", "GENC_3", "Map_Label", "name", "groups", "state", "side_a", "side_b", "as_of",
             "confidence", "label", "g")


def _osm_areas() -> bytes:
    """OpenStreetMap's outlines of the breakaways Natural Earth draws ~1 km coarse (world.OSM_AREAS), as Overpass
    answers them (`out geom`)."""
    from monitor.geo import world
    ids = ",".join(str(r) for r in sorted(world.OSM_AREAS.values()))
    b = _get(OVERPASS + quote(f"[out:json][timeout:180];rel(id:{ids});out geom;"), timeout=240)
    if not json.loads(b).get("elements"):
        raise OSError("Overpass answered no relations")
    return b


def _atlynx_zones() -> bytes:
    """The Atlynx de facto map's own zones (the owner's reference; their drawing, kept local): each Custom Borders
    archive read at ZONE_Z, a feature's pieces across tiles unioned — who holds it and its codes, no descriptions —
    and its dispute archives (who holds, who claims: Kashmir, the Armenia–Azerbaijan heights, Essequibo …)."""
    from monitor.geo import parse
    out, names, disputes = {}, [], []
    for js in _atlynx_scripts('Url)("'):
        names += parse.atlynx_zone_names(js)
        disputes += parse.atlynx_dispute_names(js)
    urls = {n: ATLYNX_TILES + n for n in names or ATLYNX_ZONES}
    urls |= {n.split("/")[-1]: ATLYNX_ROOT + quote(n) for n in disputes or ATLYNX_DISPUTES}
    for name, url in urls.items():
        out[name] = _atlynx_archive(_get(url + ".pmtiles"))
        time.sleep(1)
    return json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()


def _atlynx_archive(b: bytes) -> list[dict]:
    """One archive's zones read at ZONE_Z: each feature's pieces across tiles unioned, simplified by world.ZTOL (at
    0.01° Beirut's Hezbollah ground grew a spike 600 m past Atlynx's line)."""
    from monitor.geo import pmtiles, world
    groups: dict[tuple, list] = {}
    for z, x, y, t in pmtiles.tiles(b, min(pmtiles.header(b)["maxzoom"], ZONE_Z)):
        for f in pmtiles.decode(t, z, x, y):
            if f["geometry"].geom_type.endswith("Polygon"):
                props = tuple((k, str(f["props"][k]).strip()) for k in ZONE_KEYS if f["props"].get(k) is not None)
                groups.setdefault((f["layer"], props), []).append(f["geometry"])
    return [{"layer": layer, "props": dict(props), "geometry": g} for (layer, props), parts in groups.items()
            if (g := world._geojson(shapely.union_all(parts).simplify(world.ZTOL))) is not None]


ENERGY_MONTH = "2026-10"                # the energy layer's month when the Atlynx config names none
ENERGY_Z = 8                            # the pipelines read at this zoom (a unit ~40 m), merged per line
PIPE_SHOWN = ("op", "con", "pro")       # operating, building, proposed (cancelled, shelved, retired, idle: not drawn)


def _atlynx_energy() -> bytes:
    """The Atlynx map's energy layer (Global Energy Monitor's pipeline and LNG terminal trackers, CC BY 4.0, as it
    serves them; its own oil-terminal list): each pipeline's route merged per line, its facts (`parse.atlynx_energy`)."""
    from monitor.geo import parse, pmtiles, world
    month = ENERGY_MONTH
    for js in _atlynx_scripts("energy_lines_"):
        month = parse.atlynx_energy_month(js) or month
        break
    b = _get(f"{ATLYNX_ROOT}energy/energy_lines_{month}.pmtiles", timeout=300)
    routes: dict[str, list] = {}
    for z, x, y, t in pmtiles.tiles(b, min(pmtiles.header(b)["maxzoom"], ENERGY_Z)):
        for f in pmtiles.decode(t, z, x, y):
            if f["props"].get("id") and f["props"].get("s") in PIPE_SHOWN:
                routes.setdefault(f["props"]["id"], []).append(f["geometry"])
    got = {}
    for name in ("lines", "lng", "oil-terminals"):
        time.sleep(1)
        got[name] = json.loads(_get(f"{ATLYNX}/data/energy-{name}-{month}.json", timeout=120))
    out = parse.atlynx_energy(got["lines"], got["lng"], got["oil-terminals"])
    out["pipes"] = [{**out["pipes"].get(i, {}), "id": i, "geometry": g} for i, parts in routes.items()
                    if (g := world._geojson_lines(shapely.line_merge(shapely.union_all(parts)))) is not None]
    out["month"] = month
    return json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()


def _atlynx_scripts(marker: str):
    """The Atlynx /defacto page's scripts that carry `marker`, paced."""
    page = _get(f"{ATLYNX}/defacto").decode("utf-8", "replace")
    for src in dict.fromkeys(re.findall(r'src="(/_next/static/chunks/[^"]+\.js)"', page)):
        js = _get(ATLYNX + src).decode("utf-8", "replace")
        if marker in js:
            yield js
        time.sleep(0.2)


def _atlynx_reach() -> bytes:
    """Who reaches beyond its ground on the Atlynx de facto map — a state's influence, proxies and partners, pairs of
    allied sides, the Iran-backed militias' sites in Iraq — from every one of its page's scripts (the layers, legends and
    lists are spread over them) → facts only (`parse.atlynx_reach`: their descriptions are never kept)."""
    from monitor.geo import parse
    out = parse.atlynx_reach("".join(_atlynx_scripts("")))
    if not out["inf"] or not out["sites"]["rows"]:
        raise OSError("no reach found in the Atlynx scripts")       # the last good file stays
    return json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()


def _atlynx_bases() -> bytes:
    """The foreign bases on the Atlynx de facto map (the owner's reference): the page's scripts, until the one that
    carries the list → facts only (`parse.atlynx_js`; their descriptions are never kept)."""
    from monitor.geo import parse
    out = {}
    for js in _atlynx_scripts("participatingNations"):   # the list is split over several scripts: every one of them
        out.update({(r["name"], r["op"]): r for r in parse.atlynx_js(js)})
    if not out:
        raise OSError("the Atlynx page names no script with its bases list")
    return json.dumps(list(out.values()), ensure_ascii=False).encode()


def ucdp_links(page: str) -> dict[str, list[str]]:
    """The downloads page's current files: candidate GED (monthly, this year) and UCDP/PRIO armed conflicts. Pure."""
    hrefs = re.findall(r'href="(https://ucdp\.uu\.se/downloads/[^"]+)"', page)
    return {"candidate": sorted({h for h in hrefs if "/candidateged/" in h and h.endswith(".csv")}),
            "acd": [h for h in hrefs if "/ucdpprio/" in h and h.endswith("-csv.zip")][:1],
            "actor": [h for h in hrefs if "/actor/" in h and h.endswith("-csv.zip")][:1]}


def _ucdp_page() -> dict[str, list[str]]:
    return ucdp_links(_get(UCDP_DOWNLOADS).decode("utf-8", "replace"))


def _ucdp_events() -> bytes:
    """This year's candidate events: the year-to-date file plus every later monthly one, one CSV. Each file is a
    versioned release (GEDEvent_v26_0_10.csv never changes): kept by name in local/geo/ucdp/, asked once (the
    year-to-date one is ~13 MB at UCDP's ~100 kB/s); names UCDP no longer lists are deleted."""
    files = _ucdp_page()["candidate"]
    if not files:
        raise OSError("UCDP: no candidate event file listed")
    year = datetime.now(timezone.utc).year % 100
    files = [f for f in files if f"_v{year}_" in f] or files
    kept = GEO_DIR / "ucdp"
    names = {f.rsplit("/", 1)[-1] for f in files}
    for old in kept.glob("*.csv") if kept.is_dir() else []:
        if old.name not in names:
            old.unlink()
    out, header = [], None
    for f in files:
        p = kept / f.rsplit("/", 1)[-1]
        if p.is_file():
            text = p.read_text(encoding="utf-8")
        else:
            text = _get(f, timeout=300).decode("utf-8", "replace")
            write_text_atomic(p, text)
        lines = text.splitlines(keepends=True)
        if not lines:
            continue
        if header is None:
            header = lines[0]
            out.append(header)
        out += lines[1:]
    return "".join(out).encode()


def _ucdp_acd() -> bytes:
    acd = _ucdp_page()["acd"]
    if not acd:
        raise OSError("UCDP: no armed-conflict file listed")
    return _get(acd[0], timeout=120)


def _ucdp_actors() -> bytes:
    actor = _ucdp_page()["actor"]
    if not actor:
        raise OSError("UCDP: no actor file listed")
    return _get(actor[0], timeout=120)


def _fred() -> bytes:
    """One ask per series (asked together FRED zips them by frequency and leaves some out): {id: csv}."""
    out = {}
    for sid in FRED:
        try:
            out[sid] = _get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}", timeout=60).decode("utf-8")
        except OSError:
            continue                          # one missing series never costs the others
    if not out:
        raise OSError("FRED answered no series")
    return json.dumps(out).encode()


def _wiki_control() -> bytes:
    """The conflict map modules monitor.geo.control reads ({title: {text, rev}}), one at a time as Wikipedia asks;
    a module that does not answer keeps its last good text."""
    from monitor.geo import control
    wiki = "https://en.wikipedia.org/w/"
    q = {"action": "query", "prop": "revisions", "rvprop": "timestamp", "format": "json", "formatversion": "2",
         "titles": "|".join(f"Module:{t}" for t in control.MODULES)}
    revs = {p["title"].removeprefix("Module:"): p["revisions"][0]["timestamp"]
            for p in json.loads(_get(wiki + "api.php?" + urlencode(q)))["query"]["pages"] if p.get("revisions")}
    old = json.loads(path("wiki_control").read_text(encoding="utf-8")) if path("wiki_control").is_file() else {}
    out = {}
    for t in control.MODULES:
        try:
            out[t] = {"text": _get(wiki + "index.php?" + urlencode({"title": f"Module:{t}", "action": "raw"})).decode("utf-8"),
                      "rev": revs.get(t)}
            time.sleep(1)
        except OSError:
            if t in old:
                out[t] = old[t]
    if not out:
        raise OSError("Wikipedia answered no conflict map")
    return json.dumps(out).encode()


GEOBOUNDARIES = "https://www.geoboundaries.org/api/current/gbOpen/{}/ADM{}/"


def _districts() -> bytes:
    """Official district borders (geoBoundaries gbOpen, its simplified files) of every country a conflict map is
    read for — the finest level it has: ADM3, else 2, else 1. A country that does not answer keeps its last good."""
    from monitor.geo import control
    old = json.loads(path("districts").read_text(encoding="utf-8")) if path("districts").is_file() else {}
    out = {}
    for iso in sorted({control.DISTRICTS_OF.get(i, i) for m in control.MODULES.values() for i in m} | control.DISTRICTS_ALSO):
        try:
            # a country read only for where groups are active: its districts (ADM2), not every subdistrict
            alone = iso in control.UCDP_PRESENCE and not any(iso in m for m in control.MODULES.values())
            for lvl in (2, 1) if alone else (3, 2, 1):
                try:
                    d = json.loads(_get(GEOBOUNDARIES.format(iso, lvl)))
                except HTTPError as e:
                    if e.code == 404:           # no such level for it: the next coarser one
                        continue
                    raise
                out[iso] = {"level": f"ADM{lvl}", "year": d.get("boundaryYearRepresented"),
                            "source": d.get("boundarySource"), "licence": d.get("boundaryLicense"),
                            "shapes": [f["geometry"] for f in json.loads(_get(d["simplifiedGeometryGeoJSON"],
                                                                                timeout=300))["features"]]}
                break
            time.sleep(1)
        except OSError:
            if iso in old:
                out[iso] = old[iso]
    if not out:
        raise OSError("geoBoundaries answered no country")
    return json.dumps(out).encode()


# Colombia's Centro Nacional de Memoria Histórica, SIEVCAC: its case tables on datos.gov.co (Socrata, keyless)
SIEVCAC = {"AB": "39qq-a72j", "AP": "3xsy-8xcp", "AS": "sysu-pezb", "RU": "hzd2-7ea7", "MI": "grup-7tjb",
           "SE": "cdw6-jexv", "MA": "d78j-f66e", "AT": "yfd7-8c9d"}     # combats, attacks on towns, killings, recruiting,
SIEVCAC_YEARS = 3                                                       # mines, kidnaps, massacres, bombings


def _sievcac() -> bytes:
    """Every case of the last SIEVCAC_YEARS calendar years from each table (whole rows: the tables name their group
    and point columns differently) and when the data was last updated."""
    since, out, upd = datetime.now(timezone.utc).year - SIEVCAC_YEARS + 1, {}, []
    for code, rid in SIEVCAC.items():
        q = urlencode({"$where": f"a_o >= {since}", "$limit": 50000})
        out[code] = json.loads(_get(f"https://www.datos.gov.co/resource/{rid}.json?{q}", timeout=180))
        upd.append(json.loads(_get(f"https://www.datos.gov.co/api/views/{rid}.json")).get("rowsUpdatedAt") or 0)
        time.sleep(1)
    return json.dumps({"updated": max(upd), "since": since, "tables": out}, ensure_ascii=False).encode()


BASES_PAGE = "List of countries with overseas military bases"


SEA_LANES = "https://raw.githubusercontent.com/genthalili/searoute-py/main/searoute/data/marnet_searoute.geojson"


def _bases() -> bytes:
    """Wikipedia's list of countries with overseas military bases (wikitext, revision, its date) and the coordinates
    of every article it links — 50 titles an ask, paced; a title's redirect and spelling map back to it."""
    from monitor.geo import parse
    wiki = "https://en.wikipedia.org/w/api.php?"
    page = json.loads(_get(wiki + urlencode({"action": "parse", "page": BASES_PAGE, "prop": "wikitext|revid",
                                              "format": "json", "formatversion": "2"})))["parse"]
    rev = json.loads(_get(wiki + urlencode({"action": "query", "prop": "revisions", "rvprop": "timestamp", "format": "json",
                                             "formatversion": "2", "titles": BASES_PAGE})))["query"]["pages"][0]
    titles = sorted(set(parse.wiki_links(page["wikitext"])))
    coords = {}
    for i in range(0, len(titles), 50):
        time.sleep(1)
        j = json.loads(_get(wiki + urlencode({"action": "query", "prop": "coordinates", "redirects": "1", "colimit": "max",
                                               "format": "json", "formatversion": "2", "titles": "|".join(titles[i:i + 50])})))["query"]
        back: dict[str, set] = {}
        for r in j.get("normalized", []) + j.get("redirects", []):
            back.setdefault(r["to"], set()).add(r["from"])
        for pg in j.get("pages", []):
            c = (pg.get("coordinates") or [None])[0]
            if not c:
                continue
            names, todo = {pg["title"]}, [pg["title"]]
            while todo:                         # a redirect of a normalized spelling: every name it was asked by
                for f in back.get(todo.pop(), ()):
                    if f not in names:
                        names.add(f)
                        todo.append(f)
            for n in names:
                coords[n] = [round(c["lon"], 3), round(c["lat"], 3)]
    return json.dumps({"rev": page.get("revid"), "ts": (rev.get("revisions") or [{}])[0].get("timestamp"),
                       "text": page["wikitext"], "coords": coords}).encode()


@dataclass(frozen=True)
class Source:
    id: str
    title: str
    what: str
    url: str                    # the page a reader checks the data against
    licence: str
    ttl_h: float
    ext: str
    get: Callable[[], bytes]


SOURCES: dict[str, Source] = {s.id: s for s in (
    Source("deepstate", "DeepStateMap", "Russian-held ground in Ukraine, contested areas", "https://deepstatemap.live",
           "used with attribution (DeepStateMap)", 12, "json",
           lambda: _get("https://deepstatemap.live/api/history/last")),
    Source("ucdp_events", "UCDP candidate events", "deadly events this year: where, who, deaths",
           "https://ucdp.uu.se/downloads/", "CC BY 4.0 (Uppsala Conflict Data Program)", 72, "csv", _ucdp_events),
    Source("ucdp_acd", "UCDP/PRIO armed conflicts", "active armed conflicts, their sides and outside backers",
           "https://ucdp.uu.se/downloads/", "CC BY 4.0 (UCDP/PRIO)", 24 * 14, "zip", _ucdp_acd),
    Source("eez", "Marine Regions maritime boundaries", "where one country's sea ends: EEZ borders (treaty, court "
           "ruling, median line, unsettled) and the 200 NM limits", "https://www.marineregions.org",
           "CC BY 4.0 (Flanders Marine Institute, VLIZ)", 24 * 90, "json", _eez),
    Source("ucdp_actors", "UCDP actors", "armed groups' full names (UCDP's events give the short one)",
           "https://ucdp.uu.se/downloads/", "CC BY 4.0 (Uppsala Conflict Data Program)", 24 * 30, "zip", _ucdp_actors),
    Source("eu_sanctions", "EU sanctions map", "EU and UN restrictive measures in force in the EU, by country",
           "https://www.sanctionsmap.eu", "© European Union, reuse authorised with acknowledgement", 24, "json",
           lambda: _get("https://www.sanctionsmap.eu/api/v1/regime")),
    Source("ofac", "US OFAC sanctions list", "every person, firm and vessel the US sanctions, under its programs",
           "https://sanctionslist.ofac.treas.gov", "public domain (US Treasury, OFAC)", 24, "csv",
           lambda: _get("https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV", 300)),
    Source("gpr", "Geopolitical Risk index", "newspaper-counted geopolitical risk, world and 44 countries, monthly",
           "https://www.matteoiacoviello.com/gpr.htm", "free with citation (Caldara & Iacoviello, AER 2022)",
           24 * 7, "xls", lambda: _get("https://www.matteoiacoviello.com/gpr_files/data_gpr_export.xls", 120)),
    Source("gpr_daily", "Geopolitical Risk index, daily", "the world index day by day",
           "https://www.matteoiacoviello.com/gpr.htm", "free with citation (Caldara & Iacoviello, AER 2022)", 24,
           "xls", lambda: _get("https://www.matteoiacoviello.com/gpr_files/data_gpr_daily_recent.xls", 120)),
    Source("chokepoints", "IMF PortWatch chokepoints", "the 28 maritime chokepoints, where and what passes",
           "https://portwatch.imf.org", "IMF PortWatch (UN Global Platform AIS), free with attribution", 24 * 30,
           "json", _portwatch_points),
    Source("ports", "IMF PortWatch ports", "~2,100 ports: vessels counted by type, main industries, share of their "
           "country's sea trade", "https://portwatch.imf.org", "IMF PortWatch (UN Global Platform AIS), free with "
           "attribution", 24 * 30, "json", _portwatch_ports),
    Source("density", "Global shipping traffic density (World Bank / IMF)", "where commercial ships sailed: AIS "
           "positions 2015–2021, sampled every 0.08° (Esri's tiled copy of the World Bank dataset)",
           "https://datacatalog.worldbank.org/search/dataset/0037580", "CC BY 4.0 (World Bank; IMF World Seaborne "
           "Trade Monitoring System)", 24 * 365, "json", _density),
    Source("transits", "IMF PortWatch daily transits", "ships through each chokepoint, day by day",
           "https://portwatch.imf.org", "IMF PortWatch (UN Global Platform AIS), free with attribution", 24, "json",
           _portwatch_daily),
    Source("wiki_control", "Wikipedia conflict maps", "who holds each town in ten wars (zones drawn here from them)",
           "https://en.wikipedia.org", "CC BY-SA 4.0 (Wikipedia contributors)", 24,
           "json", _wiki_control),
    Source("districts", "geoBoundaries districts", "official district borders the conflict zones follow (the finest "
           "level each country has)", "https://www.geoboundaries.org", "per country as geoBoundaries states it "
           "(CC BY 3.0 IGO, CC BY 4.0, ODbL …)", 24 * 90, "json", _districts),
    Source("atlynx_bases", "Atlynx: foreign military bases", "the bases on the Atlynx de facto map — who runs each, "
           "its partners, where; facts only (their descriptions are not kept)", "https://atlynxmaps.com/defacto",
           "Atlynx (atlynxmaps.com) — the owner's reference map", 24 * 7, "json", _atlynx_bases),
    Source("atlynx_reach", "Atlynx: reach beyond borders", "whose influence, proxies and partners each state has as the "
           "Atlynx map paints them (UAE, Saudi Arabia, Iran, Israel, China), sides allied to each other, and the "
           "Iran-backed militias' sites in Iraq (name, kind, last reported); facts only (their descriptions are not kept)",
           "https://atlynxmaps.com/defacto", "Atlynx (atlynxmaps.com) — the owner's reference map; their judgment",
           24 * 7, "json", _atlynx_reach),
    Source("atlynx_energy", "Atlynx: pipelines and terminals", "oil and gas pipelines operating, being built or "
           "proposed (route, capacity, length, start year, owners), LNG terminals, oil export terminals — as the Atlynx map "
           "serves them", "https://atlynxmaps.com/defacto", "Global Energy Monitor's Global Oil and Gas Infrastructure "
           "and LNG Terminals trackers (CC BY 4.0), via Atlynx (atlynxmaps.com); oil terminals: Atlynx", 24 * 30, "json",
           _atlynx_energy),
    Source("atlynx_zones", "Atlynx: de facto zones", "the zones drawn on the Atlynx de facto map (Sahel, Mexico, Congo, "
           "Sudan, Ethiopia, the Middle East, Yemen, Myanmar, Somalia, Libya, CAR, Haiti, Colombia …) — who holds each; "
           "where it covers a country it replaces our own drawing there — and its disputed territories (who holds, who "
           "claims), which replace Natural Earth's where they redraw them", "https://atlynxmaps.com/defacto",
           "Atlynx (atlynxmaps.com) — the owner's reference map; their drawing", 24 * 7, "json", _atlynx_zones),
    Source("osm_areas", "OpenStreetMap: breakaway outlines", "Transnistria, Abkhazia and South Ossetia as mapped on "
           "the ground (Natural Earth's lines are ~1 km coarse)", "https://www.openstreetmap.org",
           "ODbL (© OpenStreetMap contributors)", 24 * 30, "json", _osm_areas),
    Source("flags", "Wikidata + Wikimedia Commons: national flags", "each country's current flag (Wikidata P41) as "
           "Commons draws it, at its own proportions: the bases' markers", "https://www.wikidata.org/wiki/Property:P41",
           "Wikimedia Commons (national flags, mostly public domain)", 24 * 30, "json", _flags),
    Source("bases", "Wikipedia: overseas military bases", "which country keeps forces or bases in which (the list's "
           "rows), placed at each base's (else its town's) own coordinates", "https://en.wikipedia.org/wiki/"
           "List_of_countries_with_overseas_military_bases", "CC BY-SA 4.0 (Wikipedia contributors)", 24 * 7, "json", _bases),
    Source("sea", "Shipping lanes (Eurostat SeaRoute)", "the sea lanes between the world's ports and the passages they "
           "run through (Suez, Panama, Hormuz …): TRADE's lines follow them", "https://github.com/genthalili/searoute-py",
           "EUPL-1.2 (Eurostat SeaRoute, after ORNL's global shipping lanes) · Apache-2.0 (searoute-py)", 24 * 90, "json",
           lambda: _get(SEA_LANES)),
    Source("sievcac", "Colombia: conflict violence (CNMH SIEVCAC)", "each case of the armed conflict: where, which "
           "armed group (combats, attacks on towns, killings, recruiting, mines, kidnaps, massacres, bombings)",
           "https://micrositios.centrodememoriahistorica.gov.co/observatorio/", "CC BY-SA 4.0 (Centro Nacional de "
           "Memoria Histórica, via datos.gov.co)", 24 * 7, "json", _sievcac),
    Source("plants", "WRI Global Power Plant Database", "~35,000 power plants: where, fuel, capacity (v1.3.0, data to "
           "2019 — frozen since 2021)", "https://datasets.wri.org/dataset/globalpowerplantdatabase",
           "CC BY 4.0 (World Resources Institute)", 24 * 180, "csv",
           lambda: _get("https://raw.githubusercontent.com/wri/global-power-plant-database/master/output_database/"
                        "global_power_plant_database.csv", timeout=300)),
    Source("minerals", "World Mining Data", "production of 65 minerals and fuels by country, latest year",
           "https://www.world-mining-data.info", "free with citation (Reichl & Schatz, World Mining Data, Austrian "
           "Federal Ministry of Finance)", 24 * 30, "xlsx",
           lambda: _get("https://www.world-mining-data.info/wmd/downloads/XLS/6.4.%20Production_of_Mineral_Raw_"
                        "Materials_of_individual_Countries_by_Minerals.xlsx", 120)),
    Source("us_tariffs", "US tariff schedule (USITC)", "duties the US adds by country of origin: chapter 99, 9903 "
           "(Sections 232 / 301, reciprocal, country orders)", "https://hts.usitc.gov",
           "public domain (US International Trade Commission)", 24, "json",
           lambda: _get("https://hts.usitc.gov/reststop/exportList?from=9903.01.01&to=9903.99.99&format=JSON"
                        "&styles=false", 180)),
    Source("supply", "UN Comtrade, critical goods", "who exports and who imports chips, chipmaking machines, "
           "batteries, lithium, rare earths, copper, iron ore, oil, gas, uranium, medicines, cars, aircraft, wheat, "
           "fertilisers — shares of what reporting countries declare (Russia, Iran, the UAE, Taiwan and other "
           "non-reporters absent; hubs' exports include re-exports)",
           "https://comtradeplus.un.org", "free with attribution (United Nations Comtrade database)", 24 * 30, "json",
           _supply),
    Source("tpu", "Trade Policy Uncertainty index", "newspaper-counted trade-policy uncertainty (tariffs, trade "
           "wars), monthly", "https://www.matteoiacoviello.com/tpu.htm",
           "free with citation (Caldara, Iacoviello, Molligo, Prestipino & Raffo, JME 2020)", 24 * 7, "xlsx",
           lambda: _get("https://www.matteoiacoviello.com/tpu_files/tpu_web_latest.xlsx", 120)),
    Source("wto_ad", "WTO anti-dumping measures", "definitive anti-dumping measures each WTO member has imposed on "
           "each exporter since 1995 (imposed, not those in force)", "https://www.wto.org/english/tratop_e/adp_e/adp_e.htm",
           "WTO statistics, free with attribution", 24 * 30, "xlsx",
           lambda: _get("https://www.wto.org/english/tratop_e/adp_e/AD_MeasuresRepMemVsExp.xlsx", 120)),
    Source("wto_cv", "WTO countervailing measures", "definitive anti-subsidy duties each WTO member has imposed on "
           "each exporter since 1995 (imposed, not those in force)", "https://www.wto.org/english/tratop_e/scm_e/scm_e.htm",
           "WTO statistics, free with attribution", 24 * 30, "xlsx",
           lambda: _get("https://www.wto.org/english/tratop_e/scm_e/CV_MeasuresRepMemVsExp.xlsx", 120)),
    Source("us_retaliation", "Foreign retaliation against US tariffs (ITA)", "each partner's retaliatory tariffs "
           "against US actions: rates, since, suspended / reduced / removed as the page states",
           "https://www.trade.gov/feature-article/foreign-retaliations-timeline",
           "public domain (US Department of Commerce, International Trade Administration)", 24, "html",
           lambda: _get("https://www.trade.gov/feature-article/foreign-retaliations-timeline", 60)),
    Source("trade", "UN Comtrade", "goods exports and imports of every country by partner, latest reported year",
           "https://comtradeplus.un.org", "free with attribution (United Nations Comtrade database)", 24, "json",
           _comtrade),
    Source("fred", "FRED", "rates, spreads, dollar, oil, gas, copper, stress and policy uncertainty",
           "https://fred.stlouisfed.org", "public data (Federal Reserve Bank of St. Louis and its sources)", 12,
           "json", _fred),
)}
# Built into the tracked map files by `python -m monitor geo map`, never fetched by the screen
STATIC = (
    ("Natural Earth", "countries, label points, disputed and breakaway areas", "https://www.naturalearthdata.com",
     "public domain"),
    ("Blocs", "memberships from each organisation's own list (monitor/geo/blocs.py)", "", "facts"),
)


def path(sid: str) -> Path:
    s = SOURCES[sid]
    return GEO_DIR / f"{sid}.{s.ext}"


def _meta_file() -> Path:
    return GEO_DIR / "meta.json"


def meta() -> dict:
    try:
        return json.loads(_meta_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_meta(m: dict) -> None:
    write_text_atomic(_meta_file(), json.dumps(m, indent=1, sort_keys=True))


def fetch(sid: str, *, force: bool = False, now: float | None = None) -> bytes | None:
    """The source's raw bytes: the kept file while younger than its ttl, else asked again. A failed ask keeps
    the kept file (None when there never was one) and records the error in meta.json."""
    s, p = SOURCES[sid], path(sid)
    now = time.time() if now is None else now
    if not force and p.exists() and now - p.stat().st_mtime < s.ttl_h * 3600:
        return p.read_bytes()
    rec = meta().get(sid, {})
    try:
        data = s.get()
        if not data:
            raise OSError("empty answer")
        write_bytes_durable(p, data)
        rec = {"fetched": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"), "bytes": len(data)}
    except Exception as e:                  # noqa: BLE001 — any failure keeps the last good file
        rec = {**rec, "error": f"{type(e).__name__}: {e}"[:200],
               "error_at": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")}
        data = p.read_bytes() if p.exists() else None
    m = meta()                              # read again: an ask can take an hour (Comtrade); others wrote meanwhile
    m[sid] = rec
    _save_meta(m)
    return data


def fetch_all(*, force: bool = False) -> dict[str, bytes | None]:
    return {sid: fetch(sid, force=force) for sid in SOURCES}
