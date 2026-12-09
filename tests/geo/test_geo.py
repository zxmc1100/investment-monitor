"""GEO: country matching, map simplification, every parser on a small sample of its source's real shape, the
blocs table, the fetch fallback, and the screen end to end offline."""
import base64
import struct
import io
from urllib.parse import unquote
import json
import zlib
import zipfile

import pytest
import shapely
from shapely.geometry import mapping, shape

from monitor.geo import blocs, model, parse, sources, world
from monitor.screens import SCREENS
from monitor.screens.base import Ctx


# ── matching ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,iso", [
    ("Russia (Soviet Union)", "RUS"), ("DR Congo (Zaire)", "COD"), ("Myanmar (Burma)", "MMR"),
    ("Yemen (North Yemen)", "YEM"), ("United States of America", "USA"), ("Bosnia-Herzegovina", "BIH"),
    ("Ivory Coast", "CIV"), ("DE", "DEU"), ("deu", "DEU"), ("Germany", "DEU"), ("South Korea", "KOR"),
    ("Türkiye", "TUR"), ("Australia", "AUS"), ("Hong Kong", "HKG"), ("UK", "GBR"), ("XQ", None), ("Atlantis", None),
    (None, None)])
def test_every_spelling_a_source_uses_finds_its_country(name, iso):
    assert world.iso3(name) == iso


def test_the_country_table_and_the_map_agree():
    shapes = json.loads(world.WORLD_JSON.read_text(encoding="utf-8"))["features"]
    table = world.countries()
    assert len(table) >= 230 and {f["properties"]["iso"] for f in shapes} == set(table)
    assert {"DEU", "SGP", "LUX", "MLT", "BHR"} <= set(table)        # micro-states survive simplifying


def test_simplify_keeps_rings_closed_and_small_islands():
    square = {"type": "Polygon", "coordinates": [[[0, 0], [0.004, 0], [0.004, 0.004], [0, 0.004], [0, 0]]]}
    out = world.simplify(square)
    ring = out["coordinates"][0]
    assert ring[0] == ring[-1] and len(ring) >= 4


def test_neighbours_keep_one_border_simplified_no_gap_no_overlap():
    from shapely.geometry import shape
    t = world.BORDER_TOL
    edge = [[1 + (t / 10 if i % 2 else 0), i * 2 * t] for i in range(51)]      # a wiggle under the tolerance
    a = {"type": "Polygon", "coordinates": [[[0, 0], *edge, [0, 1], [0, 0]]]}
    b = {"type": "Polygon", "coordinates": [[[2, 0], [2, 1], *edge[::-1], [2, 0]]]}
    w, _ = world.build({"features": [{"properties": {"ISO_A3": "AAA", "NAME": "A"}, "geometry": a},
                                     {"properties": {"ISO_A3": "BBB", "NAME": "B"}, "geometry": b}]})
    sa, sb = (shape(f["geometry"]) for f in w["features"])
    assert len(sa.exterior.coords) < len(edge)                                  # simplified …
    assert sa.intersection(sb).area == 0 and abs(sa.union(sb).area - shape(a).union(shape(b)).area) < 1e-9  # … together


def test_a_country_is_one_shape_and_a_territory_names_its_state_and_wears_its_colour():
    from shapely.geometry import shape
    sq = lambda x, y, d: {"type": "Polygon", "coordinates": [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]}
    ring = {"type": "Polygon", "coordinates": [sq(0, 0, 4)["coordinates"][0], sq(1, 1, 1)["coordinates"][0][::-1]]}
    unit = lambda iso, admin, sov, typ, mc, pop, g: {"geometry": g, "properties": {
        "ISO_A3": iso, "NAME": admin, "ADMIN": admin, "SOVEREIGNT": sov, "SOV_A3": sov[:2].upper() + "1", "TYPE": typ,
        "MAPCOLOR9": mc, "POP_EST": pop}}
    w, table = world.build({"features": [
        unit("KAZ", "Kazakhstan", "Kazakhstan", "Sovereign country", 6, 2e7, ring),
        unit("KAZ", "Baykonur Cosmodrome", "Kazakhstan", "Lease", 1, 1e4, sq(1, 1, 1)),         # the ring inside it
        unit("DNK", "Denmark", "Denmark", "Sovereign country", 3, 6e6, sq(10, 0, 1)),
        unit("GRL", "Greenland", "Denmark", "Country", 9, 6e4, sq(10, 5, 2))]})
    by = {f["properties"]["iso"]: f for f in w["features"]}
    assert len(w["features"]) == 3 and shape(by["KAZ"]["geometry"]).equals(shape(sq(0, 0, 4)))  # no ring left
    assert by["KAZ"]["properties"]["mc"] == 6 and by["GRL"]["properties"]["mc"] == 3            # Denmark's colour
    assert table["GRL"]["sov"] == "DNK" and "sov" not in table["KAZ"] and "sov" not in table["DNK"]


def test_disputed_notes_read_holder_and_claimants():
    assert world._note("Admin. by India; Claimed by China", "SELF") == ("IND", ["CHN"])
    assert world._note("Self admin.; Claimed by Georgia", "SELF") == ("SELF", ["GEO"])
    assert world._note("Claimed by Pakistan and India", "SELF") == (None, ["PAK", "IND"])
    assert world._note("Admin. By Israel; Claimed by Palestine", "SELF") == ("ISR", ["PSE"])
    assert world._note("Admin. by New Caledonia for France; Claimed by Vanuatu", "SELF") == ("FRA", ["VUT"])
    assert world._note("Admin by U.K.; Claimed by Mauritius and the Seychelles", "SELF") == ("GBR", ["MUS", "SYC"])
    names = {a["name"] for a in world.disputed()}
    assert "Artsakh" not in names and "Crimea" in names


# ── blocs ────────────────────────────────────────────────────────────────────

def test_bloc_lists_have_their_official_sizes():
    size = {b: len(m) for b, (_, _, m, _, _) in blocs.BLOCS.items()}
    assert size["NATO"] == 32 and size["EU"] == 27 and size["G7"] == 7 and size["OPEC"] == 12 and size["ASEAN"] == 11
    every = {iso for _, _, m, _, _ in blocs.BLOCS.values() for iso in m}
    assert every <= set(world.countries()), every - set(world.countries())


def test_ties_are_blocs_and_an_owner_is_no_member():
    assert set(blocs.TIES) <= set(blocs.BLOCS) and set(blocs.OWNER) <= set(blocs.TIES)
    assert "USA" not in blocs.BLOCS["MNNA"][2] and blocs.of("BLR")[:1] == ["UNION"]


def test_camps_come_from_memberships_alone():
    assert blocs.align("DEU") == "WESTERN" and blocs.align("RUS") == "EASTERN"
    assert blocs.align("IND") == "BOTH" and blocs.align("CHE") == "NONE"


# ── parsers ──────────────────────────────────────────────────────────────────

EVENTS = """id,relid,type_of_violence,conflict_new_id,conflict_name,side_a,side_b,country,latitude,longitude,best,date_start
1,x,1,10,Russia - Ukraine,Government of Russia (Soviet Union),Government of Ukraine,Ukraine,48.1,37.6,12,2026-03-01
2,x,1,10,Russia - Ukraine,Government of Russia (Soviet Union),Government of Ukraine,Ukraine,48.2,37.7,8,2026-09-20
3,x,3,11,IS - Civilians,IS,Civilians,Nigeria,11.8,13.1,5,2026-09-25
4,x,2,12,A - B,A,B,Narnia,1.0,1.0,1,2026-09-30
"""


def test_ucdp_events_by_country_conflict_and_cell():
    out = parse.ucdp_events(EVENTS.encode())
    assert out["countries"]["UKR"]["deaths"] == 20 and out["countries"]["UKR"]["deaths_90d"] == 8
    assert out["countries"]["NGA"]["one-sided"] == 5
    assert out["conflicts"][0]["name"] == "Russia - Ukraine" and out["conflicts"][0]["monthly"] == {"2026-03": 12, "2026-09": 8}
    assert out["unmatched"] == ["Narnia"]                             # said, never dropped silently
    cell = next(c for c in out["cells"] if c["iso"] == "UKR")
    assert (cell["lon"], cell["lat"], cell["deaths"]) == (37.5, 48.5, 20)


def test_ucdp_acd_sides_and_backers():
    csv = ("conflict_id,location,side_a,side_a_id,side_a_2nd,side_b,side_b_id,side_b_2nd,incompatibility,territory_name,"
           "year,intensity_level,cumulative_intensity,type_of_conflict,start_date\n"
           "1,\"India, Pakistan\",Government of India,1,,Government of Pakistan,2,,1,Kashmir,2025,1,1,2,1948-10-22\n"
           "2,Yemen (North Yemen),Government of Yemen (North Yemen),3,\"Government of Saudi Arabia, Government of "
           "United Arab Emirates\",Ansarallah,4,Government of Iran,2,,2025,2,1,4,2014-01-01\n"
           "3,Chad,Government of Chad,5,,FACT,6,,2,,2024,1,1,3,2016-01-01\n")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("UcdpPrioConflict_v26_1.csv", csv)
    out = parse.ucdp_acd(buf.getvalue())
    assert out["year"] == 2025 and [c["id"] for c in out["conflicts"]] == [1, 2]
    yem = out["conflicts"][1]
    assert yem["a"] == ["YEM"] and yem["b"] == [] and yem["a_backers"] == ["SAU", "ARE"] and yem["b_backers"] == ["IRN"]
    links = model.edges({"ucdp_acd": out})
    assert {"a": "IND", "b": "PAK", "kind": "war", "conflict": 1, "intensity": 1} in links
    assert {"a": "IRN", "b": "YEM", "kind": "backs", "conflict": 2} in links    # a side with no state: where it is
    force = {**yem, "id": 9, "a_backers": ["BGD", "BTN", "BFA", "BDI", "KHM", "CMR"], "b_backers": []}
    assert not [e for e in model.edges({"ucdp_acd": {"conflicts": [force]}}) if e["kind"] == "backs"]   # a UN force: no lines


def test_eu_sanctions_by_country_and_thematic():
    raw = json.dumps({"data": [
        {"id": 2, "specification": "Belarus", "amendment": "1776895200", "adopted_by": {"data": {"title": "EU"}},
         "country": {"data": {"code": "BY"}}, "measures": {"data": [{"type": {"data": {"title": "Arms export"}}}]}},
        {"id": 9, "specification": "Cyber-attacks", "amendment": "1700000000", "adopted_by": {"data": {"title": "EU"}},
         "country": {"data": []}, "measures": {"data": []}}]}).encode()
    out = parse.eu_sanctions(raw)
    assert out["countries"]["BLR"][0]["measures"] == ["Arms export"] and out["thematic"][0]["name"] == "Cyber-attacks"
    assert out["last"] == "2026-04-22"


def test_deepstate_keeps_occupied_and_contested_only():
    sq = [[[37, 48, 0], [37.5, 48, 0], [37.5, 48.5, 0], [37, 48.5, 0], [37, 48, 0]]]
    far = [[[x + 1, y, z] for x, y, z in sq[0]]]
    feats = [{"geometry": {"type": "Polygon", "coordinates": c}, "properties": {"name": n, "fill": f}} for n, f, c in
             (("Окуповано /// Occupied /// x", "#a52714", sq), ("Статус невідомий /// Unknown status /// x", "#bcaaa4", sq),
              ("Окупована Карелія /// Temporarily occupied Karelia", "#ff5252", sq), ("Окуповано /// Occupied /// y", "#a52714", far))]
    out = parse.deepstate(json.dumps({"id": 1796507524, "map": {"features": feats}}).encode())
    assert [(a["kind"], a["holder"], a["name"]) for a in out["areas"]] == [("held", "RUS", "Occupied"), ("contested", None, "Grey zone")]
    occ = out["areas"][0]["geometry"]
    assert out["asof"] == "2026-12-05" and occ["type"] == "MultiPolygon" and len(occ["coordinates"][0][0][0]) == 2


def test_ground_a_state_holds_takes_its_colour_and_its_front_is_traced(monkeypatch):
    from shapely.geometry import box
    monkeypatch.setattr(model.control, "_shapes", lambda: {"AAA": box(0, 0, 10, 10), "BBB": box(10, 0, 20, 10)})
    zone = {"kind": "held", "holder": "BBB", "state": "BBB", "claimants": ["AAA"], "hmc": 3, "geometry": mapping(box(6, 0, 10, 10))}
    gone = {"kind": "contested", "holder": None, "claimants": ["AAA"], "geometry": mapping(box(5, 8, 6, 10))}
    (f,) = model.fronts([zone, gone])
    line = shape(f["geometry"])
    assert (f["holder"], f["claimant"]) == ("BBB", "AAA")
    assert line.length == pytest.approx(8, abs=0.1)          # x = 6 from y 0 to 8: beside the rest of AAA, not the
    assert line.bounds[0] == pytest.approx(6) and line.bounds[2] == pytest.approx(6, abs=0.02)  # grey zone, not BBB's old border
    assert model.fronts([{**zone, "hmc": None}, gone]) == []    # an armed group's ground has no front of a state


def test_armed_groups_keep_one_colour_and_never_share_one_on_a_map():
    a = [{"holder": h, "module": m, "kind": "held", "hmc": None, "towns": t} for h, m, t in
         (("JNIM", "Mali", 9), ("JNIM", "Burkina", 3), ("ALF", "Mali", 2), ("IS-GS", "Mali", 1))]
    a.append({"holder": "Israel", "module": "Mali", "kind": "held", "hmc": 4, "towns": 1})
    out = model.faction_colours(a)
    assert out[0]["fc"] == out[1]["fc"]                                    # one name, one colour, on every map
    assert len({x["fc"] for x in out[:4] if x["module"] == "Mali"}) == 3   # never two holders of one map alike
    assert "fc" not in out[4]                                              # a state's ground: the state's colour


def test_armed_groups_of_two_maps_that_meet_never_share_a_colour():
    sq = lambda x: {"type": "Polygon", "coordinates": [[[x, 0], [x + 2, 0], [x + 2, 2], [x, 2], [x, 0]]]}
    same = next(h for h in (f"G{k}" for k in range(99)) if zlib.crc32(h.lower().encode()) % model.FACTIONS
                == zlib.crc32(b"rsf") % model.FACTIONS)                   # two names that hash to one colour
    a = [{"holder": "RSF", "module": "Sudan", "kind": "held", "hmc": None, "towns": 9, "geometry": sq(0)},
         {"holder": same, "module": "Libya", "kind": "held", "hmc": None, "towns": 5, "geometry": sq(2)},
         {"holder": same, "module": "Chad", "kind": "held", "hmc": None, "towns": 1, "geometry": sq(40)}]
    out = model.faction_colours(a)
    assert out[0]["fc"] != out[1]["fc"]                                    # they touch: told apart
    assert out[2]["fc"] == out[1]["fc"]                                    # far away too: one name, one colour


def test_a_zone_cut_by_a_border_keeps_one_colour():
    sq = lambda x: {"type": "Polygon", "coordinates": [[[x, 0], [x + 2, 0], [x + 2, 2], [x, 2], [x, 0]]]}
    a = [{"name": "CNEB", "src": "atlynx", "kind": "held", "hmc": None, "towns": 0, "geometry": sq(0)},   # Colombia's piece
         {"name": "CNEB", "src": "atlynx", "kind": "held", "hmc": None, "towns": 0, "geometry": sq(2)},   # Peru's, touching
         {"name": "EMC", "src": "atlynx", "kind": "held", "hmc": None, "towns": 0, "geometry": sq(4)}]
    out = model.faction_colours(a)
    assert out[0]["fc"] == out[1]["fc"] != out[2]["fc"]


def test_an_area_is_named_once_inside_its_largest_piece():
    big = [[[0, 0], [4, 0], [4, 4], [0, 4], [0, 0]]]
    x, y = model.label_point({"type": "MultiPolygon", "coordinates": [[[[9, 9], [9.1, 9], [9.1, 9.1], [9, 9]]], big]})
    assert 0 < x < 4 and 0 < y < 4


def test_an_area_is_labelled_by_its_common_name():
    assert model.label("Ansarullah (Houthis) and allies") == "Houthis"
    assert model.label("Sunni jihadists, including al-Qaeda (AQAP), Ansar al-Sharia") == "Sunni jihadists"
    assert model.label("Puntland regional Government and allied groups") == "Puntland regional Government"
    assert model.label("Sudan People's Liberation Movement–North (al-Hilu)") == "Sudan People's Liberation Movement–North"
    assert model.label("Former SDF now part of the Syrian Armed Forces") == "Former SDF"
    assert model.label("Kuluna (Kinshasa)", "ucdp") == "Kuluna" and model.label("SPLM/A - IO", "ucdp") == "SPLM/A - IO"


def test_chokepoints_week_against_the_same_week_a_year_before():
    pts = json.dumps([{"portid": "c1", "portname": "Suez Canal", "lat": 30.6, "lon": 32.4, "vessel_count_total": 100,
                       "vessel_count_tanker": 25}]).encode()
    rows = [{"date": f"2025-11-{d:02d}", "portid": "c1", "n_total": 50} for d in range(23, 30)]
    rows += [{"date": f"2026-11-{d:02d}", "portid": "c1", "n_total": 40} for d in range(23, 30)]
    out = parse.chokepoints(pts, json.dumps(rows).encode())
    c = out["chokepoints"][0]
    assert (c["day7"], c["day7_ago"], c["chg"], c["tanker_share"]) == (40.0, 50.0, -20.0, 25.0)


def test_fred_last_month_and_year_back():
    csv = "observation_date,DGS10\n2025-12-01,4.0\n2026-11-01,4.5\n2026-12-01,5.0\n2026-12-02,\n"
    out = parse.fred(json.dumps({"DGS10": csv}).encode(), {"DGS10": "US 10Y", "DGS2": "US 2Y"})
    assert list(out) == ["DGS10"]
    assert (out["DGS10"]["last"], out["DGS10"]["day"], out["DGS10"]["m1"], out["DGS10"]["y1"]) == (5.0, "2026-12-01", 4.5, 4.0)


def test_ucdp_downloads_page_links():
    page = ('<a href="https://ucdp.uu.se/downloads/candidateged/GEDEvent_v26_0_10.csv">x</a>'
            '<a href="https://ucdp.uu.se/downloads/candidateged/GEDEvent_v26_01_26_09.csv">y</a>'
            '<a href="https://ucdp.uu.se/downloads/ucdpprio/ucdp-prio-acd-261-csv.zip">z</a>'
            '<a href="https://ucdp.uu.se/downloads/ucdpprio/ucdp-prio-acd-261-xlsx.zip">w</a>')
    links = sources.ucdp_links(page)
    assert len(links["candidate"]) == 2 and links["acd"] == ["https://ucdp.uu.se/downloads/ucdpprio/ucdp-prio-acd-261-csv.zip"]


# ── fetch and the screen ─────────────────────────────────────────────────────

def test_a_failed_ask_keeps_the_last_good_file(monkeypatch):
    answers = [b'{"map": {"features": []}}', OSError("HTTP 503")]

    def get(url, timeout=60):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(sources, "_get", get)
    assert sources.fetch("deepstate") == b'{"map": {"features": []}}'
    assert sources.fetch("deepstate", force=True) == b'{"map": {"features": []}}'
    rec = sources.meta()["deepstate"]
    assert rec["fetched"] and "HTTP 503" in rec["error"]


def test_the_screen_draws_offline_with_every_source_missing(tmp_path):
    ctx = Ctx(portfolio_csv=tmp_path / "none.csv")
    g = SCREENS["GEO"]
    pay = g.build({"daily": g.run("daily", ctx), "quote": g.run("quote", ctx)}, {})
    text = json.dumps(pay, allow_nan=False)
    assert len(text) < 300_000
    m = pay["panels"][0]
    assert m["type"] == "map" and "EXPOSURE" not in m["picks"] and len(m["nodes"]) == len(world.countries())
    assert m["areas"] and all(a["src"] == "naturalearth" and "geometry" not in a for a in m["areas"])
    assert m["areas_url"].startswith("api/geo/areas?v=")                     # the shapes: a file beside the sources
    assert m["reach"] == {"inf": {}, "ties": []} and m["reach_url"].startswith("api/geo/reach?v=")    # Atlynx's reach: none yet
    assert json.loads((sources.GEO_DIR / model.SERVED["reach"][0]).read_text(encoding="utf-8"))["rows"] == []
    shapes = json.loads((sources.GEO_DIR / model.AREAS_FILE).read_text(encoding="utf-8"))["features"]
    zones = [f for f in shapes if f["properties"]["kind"] != "front"]
    assert len(zones) == len(m["areas"]) and zones[0]["geometry"]["coordinates"]
    side = pay["panels"][-1]["views"]["SOURCES"]
    fetched = [r for r in side["rows"] if r["id"] != "universe"]       # the broker universe is a tracked file
    assert {r["state"] for r in fetched} == {"MISSING"} and "NOT CURRENT" in pay["context"]["text"]


def test_the_tui_lists_every_view(tmp_path):
    from monitor.tui import panels
    ctx = Ctx(portfolio_csv=tmp_path / "none.csv")
    g = SCREENS["GEO"]
    m = g.build({"daily": g.run("daily", ctx), "quote": g.run("quote", ctx)}, {})["panels"][0]

    class Ui:
        view = None

        def pick_of(self, p):
            return self.view

        def follow_key(self, p):
            return "UKR"

        def map_raster(self, *a):          # no picture: the list alone
            return None
    ui = Ui()
    for ui.view in m["picks"]:
        lines = panels.map_lines(m, 80, ui)                                   # the card: may be empty
        assert isinstance(lines, list) and all(isinstance(ln, list) for ln in lines)
    ui.view = "BLOCS"
    assert panels.LINES["map"](m, 80, ui)[0][0][0].startswith(" UKR")          # the cursor's own line



def test_the_tuis_exposure_names_the_cursors_lines_a_fund_with_how_much_of_it_is_there():
    from monitor.tui import panels
    m = {"pick": "EXPOSURE", "nodes": {"ITA": {"name": "Italy", "held": 6.5, "hp": [["Alpha Bank", 6.0, None], ["World Index ETF", 0.5, 1.0]]},
                                       "DEU": {"name": "Germany", "held": 44.0, "hp": [["Bravo", 44.0, None]]}}}

    class Ui:
        def pick_of(self, p):
            return None

        def follow_key(self, p):
            return "ITA"

        def map_raster(self, *a):          # no picture: the list alone
            return None
    text = ["".join(s[0] for s in ln) for ln in panels.map_lines(m, 100, Ui())]
    i = next(k for k, t in enumerate(text) if t.startswith(" ITA"))
    assert "Alpha Bank" in text[i + 1] and "6.0 %" in text[i + 1]
    assert "World Index ETF" in text[i + 2] and "0.5 % · ETF, 1.0 % of it in Italy" in text[i + 2]
    assert not any("Bravo" in t for t in text)                                   # only the cursor's lines

def _xlsx(sheets: dict[str, list[list]]) -> bytes:
    """A minimal workbook as World Mining Data writes one: shared strings, numbers inline."""
    strings, sheet_xml = [], {}
    for name, rows in sheets.items():
        cells = []
        for r, row in enumerate(rows, 1):
            cs = []
            for c, v in enumerate(row):
                ref = f"{'ABCDEFGH'[c]}{r}"
                if v is None:
                    continue
                if isinstance(v, str):
                    strings.append(v)
                    cs.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
                else:
                    cs.append(f'<c r="{ref}"><v>{v}</v></c>')
            cells.append(f'<row r="{r}">{"".join(cs)}</row>')
        sheet_xml[name] = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                           + "".join(cells) + "</sheetData></worksheet>")
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} {rns}><sheets>' + "".join(
            f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(sheet_xml, 1)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   + "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheet_xml) + 1))
                   + "</Relationships>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        for i, x in enumerate(sheet_xml.values(), 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", x)
    return buf.getvalue()


def test_minerals_shares_of_the_latest_year_with_a_total():
    head = ["Country", "unit", "2023", "2024", None, None, None, "data source"]
    raw = _xlsx({"Cobalt": [["6.4. Production …"], head,
                            ["Congo, D.R.", "metr. t", 170000, 200000, None, None, None, "r"],
                            ["Indonesia", "metr. t", 20000, 30000, None, None, None, "r"],
                            ["Narnia", "metr. t", 5, 10, None, None, None, "e"],
                            ["Total", "metr. t", 200000, 268000]],
                 "Gallium": [["…"], head, ["China", "metr. t", 900, None], ["Total", "metr. t", 910, None]]})
    out = parse.minerals(raw)
    co = out["minerals"]["Cobalt"]
    assert (co["year"], co["total"], list(co["by"])) == (2024, 268000, ["COD", "IDN"])
    assert co["by"]["COD"] == [200000, 74.63, "r"] and out["unmatched"] == ["Narnia"]
    assert out["minerals"]["Gallium"]["year"] == 2023 and out["year"] == 2024     # its own latest year with a total


def test_a_ucdp_release_is_downloaded_once(monkeypatch):
    page = ('<a href="https://ucdp.uu.se/downloads/candidateged/GEDEvent_v26_01_26_09.csv">a</a>'
            '<a href="https://ucdp.uu.se/downloads/candidateged/GEDEvent_v26_0_10.csv">b</a>')
    asked = []

    def get(url, timeout=60):
        asked.append(url.rsplit("/", 1)[-1])
        return page.encode() if url.endswith("/downloads/") else f"id,x\n{len(asked)},1\n".encode()
    monkeypatch.setattr(sources, "_get", get)
    first = sources._ucdp_events()
    asked.clear()
    assert sources._ucdp_events() == first and asked == [""]          # only the downloads page asked again
    assert first.decode().splitlines()[0] == "id,x" and len(first.decode().splitlines()) == 3


def test_country_facts_state_only_what_sources_say():
    nodes = {"UKR": {"war_level": 2, "war": {"deaths": 70000}, "sanctions": ["a"], "gpr": {"pct": 88.0},
                     "minerals": [("Titanium", 2.0, 9)]},
             "COD": {"minerals": [("Cobalt", 74.5, 1), ("Copper", 11.0, 2)]}, "CHE": {}}
    nodes["USA"] = {"war_level": 1}
    found = [{"claimants": ["UKR"], "holder": "RUS"}, {"claimants": ["UKR"], "holder": None, "name": "Unknown status"}]
    nodes["GBR"] = {}
    acd = [{"id": 1, "where": ["UKR"], "a": ["RUS"], "b": ["UKR"], "intensity": 2},
           {"id": 2, "where": ["SYR"], "a": ["USA"], "b": [], "intensity": 1},
           {"id": 3, "where": ["GBR", "USA", "YEM"], "a": ["GBR", "USA"], "b": ["YEM"], "intensity": 1}]
    f = model.country_facts(nodes, found, {"ucdp_acd": "2025"}, acd, {3: ["YEM"]})
    assert f["countries"]["UKR"] == {"war": 2, "abroad": [], "deaths": 70000, "sanctions": ["a"], "us_sanctions": [], "gpr_pct": 88.0,
                                     "contested": ["RUS", "Unknown status"], "top_minerals": [], "us_tariffs": None, "supply": [], "trade_defence": None, "retaliation": [],
                                     "exports_to": [], "imports_from": []}
    assert f["countries"]["COD"]["top_minerals"] == ["Cobalt"] and "CHE" not in f["countries"]
    # a side abroad, and an interstate conflict UCDP locates in its parties' countries but fought in Yemen this year
    assert f["countries"]["USA"]["war"] is None and f["countries"]["USA"]["abroad"] == ["SYR", "YEM"]
    assert f["countries"]["GBR"]["war"] is None and f["countries"]["GBR"]["abroad"] == ["YEM"]
    assert f["asof"] == {"ucdp_acd": "2025"}


def test_facts_are_empty_before_the_first_gather():
    assert model.facts() == {"asof": {}, "countries": {}}


def test_the_blocking_statute_is_no_sanction_on_its_country():
    shield = {"id": 38, "name": "Measures protecting against ... legislation adopted by the US", "by": "EU",
              "measures": ["Protection against the effects of the extra-territorial application of third-country's legislation"]}
    embargo = {"id": 10, "name": "Specific restrictive measures", "by": "EU", "measures": ["Arms embargo"]}
    n = model.network({"eu_sanctions": {"countries": {"USA": [shield], "CHN": [embargo]}}})
    assert "sanctions" not in n["USA"] and n["CHN"]["sanctions"] == ["Specific restrictive measures"]


def test_ofac_places_each_program_by_its_name_or_ofacs_tag_definition():
    raw = ('36,"AIRLINE A",-0- ,"CUBA",-0- ,-0- \r\n'
           '37,"BANK B",-0- ,"RUSSIA-EO14024] [UKRAINE-EO13662",-0- \r\n'
           '38,"PERSON C","individual","IRGC] [SDGT",-0- \r\n'
           '39,"FIRM D",-0- ,"UKRAINE-EO13685",-0- \r\n'
           '40,"FIRM E",-0- ,"DPRK3] [CAATSA - RUSSIA",-0- \r\n'
           '41,"FIRM F",-0- ,"NEWTAG-EO99999",-0- \r\n\x1a').encode()
    o = parse.ofac(raw)
    assert o["entries"] == 6 and o["unmatched"] == ["NEWTAG-EO99999"]          # a new program is shown, never guessed
    c = o["countries"]
    assert c["CUB"] == {"CUBA": 1} and c["IRN"] == {"IRGC": 1} and c["PRK"] == {"DPRK3": 1}
    assert c["RUS"] == {"RUSSIA-EO14024": 1, "UKRAINE-EO13662": 1, "CAATSA - RUSSIA": 1}   # EO 13662: Russia's economy
    assert c["UKR"] == {"UKRAINE-EO13685": 1} and o["thematic"] == {"SDGT": 1, "NEWTAG-EO99999": 1}
    n = model.network({"ofac": o})
    assert n["RUS"]["us"][0] == ("CAATSA - RUSSIA", 1) and "us" not in n["DEU"]


def test_trade_shares_by_partner_and_the_served_file():
    raw = json.dumps({"partners": {"0": "W00", "276": "DEU", "842": "USA", "156": "CHN", "899": "_X "},
                      "reporters": {"FRA": {"asked": "2026-12-06", "year": 2025,
                                            "X": {"0": 200.0, "276": 100.0, "842": 60.0, "899": 40.0},
                                            "M": {"0": 100.0, "156": 30.0, "276": 70.0}},
                                    "ABW": {"asked": "2026-12-06", "year": None, "X": {}, "M": {}}}}).encode()
    t = parse.trade(raw)
    assert t["year"] == 2025 and list(t["reporters"]) == ["FRA"] and t["unmatched"] == []    # "_X ": Comtrade's own area
    assert t["reporters"]["FRA"]["x"] == {"DEU": 50.0, "USA": 30.0} and t["reporters"]["FRA"]["m"]["CHN"] == 30.0
    n = model.network({"trade": t})
    assert n["FRA"]["trade"]["x"] == [("DEU", 50.0), ("USA", 30.0)] and "trade" not in n["DEU"]
    v = model.write_trade({"trade": t})
    served = json.loads((sources.GEO_DIR / model.TRADE_FILE).read_text(encoding="utf-8"))
    assert served == {"FRA": {"y": 2025, "x": {"DEU": 50.0, "USA": 30.0}, "m": {"CHN": 30.0, "DEU": 70.0}}} and len(v) == 12


def test_comtrade_stops_at_a_refusal_and_keeps_what_came(monkeypatch):
    calls = []

    def get(url, timeout=60):
        calls.append(url)
        if url.endswith("partnerAreas.json"):
            return json.dumps({"results": [{"PartnerCode": 0, "PartnerCodeIsoAlpha3": "W00"}]}).encode()
        if url.endswith("Reporters.json"):
            return json.dumps({"results": [{"reporterCode": 1, "reporterCodeIsoAlpha3": "AAA", "isGroup": False},
                                           {"reporterCode": 2, "reporterCodeIsoAlpha3": "BBB", "isGroup": False},
                                           {"reporterCode": 3, "reporterCodeIsoAlpha3": "OLD", "isGroup": False,
                                            "entryExpiredDate": "1990-12-31"}]}).encode()
        if "reporterCode=2" in url:
            raise OSError("HTTP Error 429: Too Many Requests")
        return json.dumps({"data": [{"flowCode": "X", "partnerCode": 0, "primaryValue": 5.0}]}).encode()
    monkeypatch.setattr(sources, "_get", get)
    monkeypatch.setattr(sources, "TRADE_PACE_S", 0)
    d = json.loads(sources._comtrade())
    assert list(d["reporters"]) == ["AAA"] and d["reporters"]["AAA"]["X"] == {"0": 5.0}
    assert not any("reporterCode=3" in u for u in calls)                     # a reporter that no longer exists


def test_the_universe_view_lists_a_countrys_names_most_traded_first_within_its_budget():
    from monitor.screens import geo as screen
    un = {"DEU": [{"tkr": f"D{i}.DE", "name": f"Firm {i}", "sector": "Industrials", "turn": 100.0 - i} for i in range(3000)],
          "FRA": [{"tkr": "F.PA", "name": "One", "sector": None, "turn": None}]}
    v = screen._names(un)
    assert len(json.dumps(v["rows_by_key"])) <= screen.UNIVERSE_BYTES and v["enter"] == "SEC {key}"
    deu = v["rows_by_key"]["DEU"]
    assert deu["rows"][0]["tkr"] == "D0.DE" and deu["context"].startswith(f"{len(deu['rows'])} OF 3000 LIVE NAMES")
    assert v["rows_by_key"]["FRA"]["rows"] == [{"tkr": "F.PA", "name": "One", "sector": None, "turn": None, "_i": 0}]


def test_a_fresh_download_without_a_universe_lists_no_names(monkeypatch, tmp_path):
    """A new install has no universe file: the lookup's frame is empty, its `live` column of no rows is typed object —
    and df[that] picked COLUMNS (none), so the sort by turnover raised KeyError and GEO's quote tier failed."""
    from monitor.screens import geo as screen
    empty = screen.lookup.load_universe(tmp_path)                 # no universe file there
    assert screen.lookup.search("SAP", root=tmp_path) == []
    monkeypatch.setattr(screen.lookup, "load_universe", lambda: empty)
    assert screen._universe() == {"universe": {}, "universe_audit": {"records": 0, "unplaced": {}, "elsewhere": []}}


def test_every_broker_name_is_placed_on_a_country_or_named_in_sources(monkeypatch, tmp_path):
    import pandas as pd
    from monitor.screens import geo as screen
    df = pd.DataFrame({"ticker": ["A.L", "B.DE", "C.X", "J.T"], "name": ["A", "B", "C", "J"],
                       "country": ["UK", "DE", "Atlantis", "DE"], "isin": ["JE00X", "DE00X", "", "JP00X"],
                       "sector": ["x", "y", None, "z"], "med_turnover": [1e6, 2e6, float("nan"), 5e5],
                       "live": [True, True, True, True]})
    monkeypatch.setattr(screen.lookup, "load_universe", lambda: df)
    u = screen._universe()                                   # a Jersey ISIN is a domicile; a Japanese one is a look
    assert set(u["universe"]) == {"GBR", "DEU"} and u["universe_audit"] == {
        "records": 4, "unplaced": {"Atlantis": 1}, "elsewhere": ["J.T ISIN JP ≠ DEU"]}
    monkeypatch.setitem(screen.meta.PORTFOLIO_COUNTRY_MAP, "J.T", "Japan")          # settings [countries]
    fixed = screen._universe()
    assert [r["tkr"] for r in fixed["universe"]["JPN"]] == ["J.T"] and fixed["universe_audit"]["elsewhere"] == []
    g = SCREENS["GEO"]
    pay = g.build({"daily": g.run("daily", Ctx(portfolio_csv=tmp_path / "none.csv")), "quote": {"exposure": {}, **u}}, {})
    row = next(r for r in pay["panels"][-1]["views"]["SOURCES"]["rows"] if r["id"] == "universe")
    assert row["records"] == 4 and row["unmatched"] == 1 and row["note"] == (
        "UNPLACED: Atlantis ×1 · 1 WITH AN ISIN FROM ANOTHER COUNTRY (NOT ADR / OFFSHORE), CHECK: J.T ISIN JP ≠ DEU · "
        "FIX ONE WITH [countries] IN settings.toml")
    assert [r["tkr"] for r in pay["panels"][-1]["views"]["Ω"]["rows_by_key"]["GBR"]["rows"]] == ["A.L"]


def test_a_long_ask_keeps_what_others_recorded_meanwhile(monkeypatch):
    def slow():                                     # another source finishes while this one is still asking
        sources._save_meta({**sources.meta(), "ofac": {"fetched": "x", "bytes": 1}})
        return b"{}"
    monkeypatch.setitem(sources.SOURCES, "trade", sources.SOURCES["trade"].__class__(
        **{**sources.SOURCES["trade"].__dict__, "get": slow}))
    sources.fetch("trade", force=True)
    assert set(sources.meta()) >= {"ofac", "trade"}


def test_us_tariff_headings_by_the_origin_they_name():
    raw = json.dumps([
        {"htsno": "9903.01.01", "description": "Except for products described in heading 9903.01.02, articles the "
         "product of Mexico, as provided for in U.S. note 2(a)", "general": "The duty provided in the applicable subheading + 25%"},
        {"htsno": "9903.01.02", "description": "Articles the product of Mexico that are donations",
         "general": "The duty provided in the applicable subheading"},                     # adds nothing: left out
        {"htsno": "9903.02.20", "description": "Articles the product of the European Union, as provided", "general": "15%"},
        {"htsno": "9903.01.51", "description": "articles the product of Côte d`Ivoire or Namibia, as provided",
         "general": "The duty provided in the applicable subheading + 21%"},
        {"htsno": "9903.88.15", "description": "Products of China and Hong Kong, as provided", "general": "+ 7.5%"},
        {"htsno": "9903.02.99", "description": "Articles the product of Bosnia and Herzegovina", "general": "No change"},
        {"htsno": "9903.92", "description": "Effective on or after 2024, of overhead cranes", "general": ""}]).encode()
    t = parse.us_tariffs(raw)
    c = t["countries"]
    assert t["lines"] == 4 and t["unmatched"] == [] and "BIH" not in c
    assert c["MEX"] == [{"h": "9903.01.01", "add": 25.0, "flat": None, "what": c["MEX"][0]["what"]}]
    assert c["DEU"][0]["flat"] == 15.0 and c["FRA"] == c["DEU"]                    # the EU: its members
    assert [x["h"] for x in c["CIV"]] == [x["h"] for x in c["NAM"]] == ["9903.01.51"]
    assert c["CHN"][0]["add"] == c["HKG"][0]["add"] == 7.5
    n = model.network({"us_tariffs": t})
    assert n["MEX"]["tariffs"] == {"n": 1, "add": [25.0, 25.0], "flat": None} and "tariffs" not in n["USA"]


def test_supply_shares_of_what_reporters_declare_and_each_exporters_rank(monkeypatch, tmp_path):
    ref = {"results": [{"reporterCode": 156, "reporterCodeIsoAlpha3": "CHN"},
                       {"reporterCode": 410, "reporterCodeIsoAlpha3": "KOR"},
                       {"reporterCode": 97, "reporterCodeIsoAlpha3": "EUR", "isGroup": True}]}
    asked = []

    def get(url, timeout=60):
        asked.append(url)
        if "Reporters.json" in url:
            return json.dumps(ref).encode()
        if "cmdCode=2846&" in url:                         # asked first (never asked: code order)
            return json.dumps({"count": 4, "data": [
                {"reporterCode": 156, "flowCode": "X", "primaryValue": 300}, {"reporterCode": 410, "flowCode": "X",
                 "primaryValue": 100}, {"reporterCode": 97, "flowCode": "X", "primaryValue": 999},   # a group: never
                {"reporterCode": 156, "flowCode": "M", "primaryValue": 400}]}).encode()
        raise OSError("HTTP Error 429")                    # refused after the first good: the run stops, keeps it
    monkeypatch.setattr(sources, "_get", get)
    monkeypatch.setattr(sources, "GOODS", {"8542": "Chips", "2846": "Rare earths"})
    monkeypatch.setattr(sources, "TRADE_PACE_S", 0)
    p = parse.supply(sources._supply())
    assert list(p["goods"]) == ["2846"]
    ree = p["goods"]["2846"]
    assert ree["x"] == [["CHN", 75.0], ["KOR", 25.0]] and ree["m"] == [["CHN", 100.0]] and ree["n"] == 2
    n = model.network({"supply": p})
    assert n["KOR"]["supply"] == [("Rare earths", 25.0, 2)] and "supply" not in n["USA"]


def test_trade_policy_uncertainty_monthly_in_the_gpr_shape():
    import io
    import zipfile
    rows = [("DATE", "N7", "TPU_RAW", "TPU_SHARE", "TPU")] + [(str(46000 + 30 * i), "1", "1", "0", str(v))
                                                              for i, v in enumerate([10, 20, 30, 40])]
    cells = "".join("<row>" + "".join(f'<c r="{"ABCDE"[j]}{i + 1}"' + (f' t="s"><v>{j}</v></c>' if i == 0 else f'><v>{v}</v></c>')
                                      for j, v in enumerate(r)) + "</row>" for i, r in enumerate(rows))
    shared = "".join(f"<si><t>{h}</t></si>" for h in rows[0])
    sheet = f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{cells}</sheetData></worksheet>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   '<sheet name="TPU_MONTHLY" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{shared}</sst>')
    t = parse.tpu(buf.getvalue())
    assert t["now"] == 40 and t["pct"] == 100 and t["avg12"] == 20 and len(t["series"]) == 4


def _sheet(sheet: str, rows: list[dict]) -> bytes:
    """A one-sheet .xlsx of {column letter: text} rows (every cell a shared string), for parse.xlsx."""
    import io
    import zipfile
    strings = [v for r in rows for v in r.values()]
    cells = "".join(f'<row r="{i + 1}">' + "".join(f'<c r="{c}{i + 1}" t="s"><v>{strings.index(v)}</v></c>'
                                                     for c, v in r.items()) + "</row>" for i, r in enumerate(rows))
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
                   f'relationships"><sheets><sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{cells}</sheetData></worksheet>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
    return buf.getvalue()


def test_wto_measures_by_member_and_exporter_the_eu_as_one():
    raw = _sheet("Reporting Member vs Exporter", [
        {"A": "Definitive Anti-dumping Measures: Reporting Member vs Exporter 01/01/1995-30/06/2026"},
        {"B": "Reporting Member"},
        {"A": "Exporter", "B": "European Union5", "C": "Saudi Arabia, Kingdom of2", "D": "United States", "E": "Total"},
        {"A": "China", "B": "142", "C": "7*", "D": "187", "E": "336"},
        {"A": "European Union", "D": "34", "E": "34"},
        {"A": "Serbia and Montenegro", "D": "1", "E": "1"},
        {"A": "Total", "B": "142", "C": "*", "D": "222"},
        {"A": "1 a note"}])
    w = parse.wto_measures(raw)
    assert w["period"] == ["1995-01-01", "2026-06-30"] and w["joint"] == ["SAU"]
    assert w["by"] == {"EU": {"CHN": 142}, "SAU": {"CHN": 7}, "USA": {"CHN": 187, "EU": 34}}
    assert w["unmatched"] == ["Serbia and Montenegro"]
    n = model.network({"wto_ad": w, "wto_cv": {"by": {"USA": {"CHN": 3}}}})
    assert n["CHN"]["defence"] == {"on": 339, "who": [("USA", 190), ("EU", 142), ("SAU", 7)], "by": 0, "at": [],
                                   "as_eu": False}
    assert n["DEU"]["defence"] == {"on": 34, "who": [("USA", 34)], "by": 142, "at": [("CHN", 142)], "as_eu": True}


def test_us_retaliation_rows_states_from_the_pages_own_words():
    page = """<main><h2>Section 232 Steel and Aluminum Retaliations</h2><table><tr><th>Country</th></tr>
      <tr><td rowspan="2">The European Union</td><td rowspan="2">In June 2018 …</td><td>Reg</td><td>Annex 1: 10% Tariffs</td><td>June 20, 2018*</td></tr>
      <tr><td>Annex 2: 25% Tariffs</td><td>December 1, 2021* *All suspended as of October 31, 2021</td></tr>
      <tr><td>Canada</td><td>…</td><td>Canada’s Announcement</td><td>25% Tariffs</td><td>March 13, 2025* * Suspended September 1, 2025, for all but steel</td></tr>
      <tr><td>Atlantis</td><td>…</td><td>x</td><td>5% Tariffs</td><td>May 1, 2020</td></tr></table>
      <h2>Section 301 Retaliations</h2><table><tr><td>China</td><td>…</td><td>List 1</td><td>15%, 25% Tariffs</td><td>April 18, 2018</td></tr>
      <tr><td>The United Kingdom</td><td>…</td><td>x</td><td></td><td>In a joint statement on June 17, 2021, the UK announced a suspension.</td></tr></table></main>"""
    r = parse.us_retaliation(page.encode())
    by = {}
    for m in r["measures"]:
        by.setdefault(m["iso"], []).append(m)
    assert r["unmatched"] == ["Atlantis"] and len(by["DEU"]) == 2 and len(by["FRA"]) == 2
    assert [(m["rates"], m["since"], m["state"]) for m in by["DEU"]] == [("Annex 1: 10%", "2018-06-20", "SUSPENDED"),
                                                                         ("Annex 2: 25%", "2021-12-01", "SUSPENDED")]
    assert (by["CAN"][0]["state"], by["CHN"][0]["state"], by["CHN"][0]["action"]) == ("PARTLY SUSPENDED", "IN FORCE", "Section 301")
    assert (by["GBR"][0]["since"], by["GBR"][0]["rates"], by["GBR"][0]["state"]) == (None, None, "SUSPENDED")


def test_a_country_is_named_as_itself_not_as_a_territory_it_holds():
    assert world.countries()["FRA"]["name"] == "France" and world.countries()["AUS"]["name"] == "Australia"
    assert all(world.ALIASES[i][0] == world.countries()[i]["name"] for i in world.ALIASES if i in world.countries())


def test_a_base_is_placed_at_the_spots_its_row_links_inside_its_host():
    text = """==Russia==
{| class="wikitable"
! Country
! Details
! No.
|-
! {{Flag|Armenia}}
| [[Russian 102nd Military Base]] in [[Gyumri]], run from [[Moscow]].<ref>see [[Paris]]</ref>
| Est. 3,214
|}
==Turkey==
{| class="wikitable"
|-
| {{BIH}} ||[[Fatih Sultan Mehmet Barracks]]|| 242 troops under EUFOR.
|}"""
    coords = {"Russian 102nd Military Base": [43.83, 40.79], "Gyumri": [43.84, 40.79], "Moscow": [37.6, 55.75],
              "Paris": [2.3, 48.8], "Fatih Sultan Mehmet Barracks": [18.4, 43.85]}
    d = parse.bases(json.dumps({"text": text, "coords": coords, "ts": "2026-12-03T00:59:24Z"}).encode())
    got = {(b["op"], b["host"], b["name"], b["staff"]) for b in d["bases"]}
    assert ("RUS", "ARM", "Russian 102nd Military Base", "Est. 3,214") in got and d["asof"] == "2026-12-03"
    assert ("TUR", "BIH", "Fatih Sultan Mehmet Barracks", "242 troops under EUFOR.") in got
    assert "Paris" not in {b["name"] for b in d["bases"]}                    # a reference's link is no place
    placed = model.bases({"bases": d})                                       # Moscow: not in Armenia; Gyumri: the
    assert {b["name"] for b in placed} == {"Russian 102nd Military Base", "Fatih Sultan Mehmet Barracks"}   # base's spot
    assert {b["o2"] for b in placed} == {"RU", "TR"}


def test_the_sea_lanes_join_across_the_antimeridian_and_skip_the_arctic():
    line = lambda cs, ps=None: {"type": "Feature", "properties": {"passage": ps} if ps else {},
                                "geometry": {"type": "LineString", "coordinates": cs}}
    raw = json.dumps({"type": "FeatureCollection", "features": [
        line([[170, 0], [180, 0], [190, 0]]), line([[-170, 0], [-160, 0]]), line([[32.3, 30], [32.5, 31.2]], "suez"),
        line([[-96, 74], [-72, 72]], "northwest")]}).encode()
    g = parse.sea(raw)
    assert g["nodes"] == [[170, 0], [-170, 0], [-160, 0], [32.3, 30], [32.5, 31.2]] and g["passages"] == ["SUEZ CANAL"]
    assert [e[:2] for e in g["edges"]] == [[0, 1], [1, 2], [3, 4]] and g["edges"][2][3] == 0
    assert g["edges"][0][2] == pytest.approx(2224, abs=2)                       # 20° along the equator, in km


def test_a_country_ships_from_the_coast_of_its_main_piece_and_trades_overland_with_neighbours():
    g = {"nodes": [[-9.6, 38.7], [-52.3, 4.9], [-109.2, 10.3], [2.3, 51.1], [5.0, 43.2]], "edges": [], "passages": []}
    model.write_sea({"sea": g})
    d = json.loads((sources.GEO_DIR / "sea_map.json").read_text(encoding="utf-8"))
    assert d["coast"]["PRT"] == [0] and d["coast"]["FRA"] == [3, 4]          # not French Guiana's, not Clipperton's
    assert len(d["coast"]["CHE"]) == 3 and "ESP" in d["adj"]["PRT"] and "DEU" in d["adj"]["FRA"]


def test_sievcac_names_each_armed_group_of_a_case_at_its_point_and_drops_the_state_and_slips():
    pt = lambda x, y: {"type": "Point", "coordinates": [x, y]}
    raw = json.dumps({"updated": 1795104051, "tables": {         # 2026-11-19
        "AB": [{"a_o": "2026", "mes": "6", "descripci_n_grupo_armado": "EJÉRCITO NACIONAL",
                "descripci_n_grupo_armado_1": "ELN", "descripci_n_grupo_armado_2": "DISIDENCIA FARC",
                "latitud_longitud": pt(-74.1, 4.2)}],
        "AS": [{"a_o": "2025", "mes": "3", "descripci_n_presunto": "PRESENCIA GAO SIN ATRIBUCIÓN", "latitud": pt(-75, 2)},
               {"a_o": "2025", "mes": "4", "descripci_n_presunto": "URABEÑOS/AUTODEFENSAS GAITANISTAS DE COLOMBIA/"
                "ÁGUILAS NEGRAS/CLAN ÚSUGA", "latitud": pt(-75.6, 7.9)},
               {"a_o": "2026", "mes": "12", "descripci_n_presunto": "ELN", "latitud": pt(-72, 7)}]}}).encode()
    d = parse.sievcac(raw)
    assert d["asof"] == "2026-11-19" and d["latest"] == "2026-06"
    assert d["cases"] == [[2026, 6, -74.1, 4.2, "ELN"], [2026, 6, -74.1, 4.2, "FARC dissidents"],
                          [2025, 4, -75.6, 7.9, "Clan del Golfo"]]


def test_power_plants_keep_the_big_and_the_nuclear_and_sum_every_plant_by_fuel():
    raw = ("country,name,capacity_mw,latitude,longitude,primary_fuel\n"
           "FRA,Big Coal,1200,47.1,2.2,Coal\nFRA,Small Gas,50,48,2,Gas\nFRA,Small Reactor,40,45,1,Nuclear\n"
           "FRA,Bad,,1,1,Gas\nDEU,Big Wind,400,54,8,Wind\n").encode()
    d = parse.plants(raw)
    assert [x[4] for x in d["plants"]] == ["Big Coal", "Big Wind", "Small Reactor"]     # largest first
    assert d["fuels"] == ["Coal", "Nuclear", "Wind"] and d["plants"][0][:4] == [2.2, 47.1, 0, 1200]
    assert d["by"]["FRA"] == {"Coal": 1200, "Gas": 50, "Nuclear": 40}
    n = model.network({"plants": d})
    assert n["FRA"]["power"]["fossil"] == pytest.approx(100 * 1250 / 1290, abs=0.1) and n["FRA"]["power"]["mw"] == 1290


def test_ports_busiest_first_with_their_main_kind_of_ship():
    raw = json.dumps([
        {"portname": "Small", "ISO3": "NLD", "lat": 52, "lon": 4, "vessel_count_total": 10, "vessel_count_tanker": 9},
        {"portname": "Big", "ISO3": "NLD", "lat": 51.95, "lon": 4.05, "vessel_count_total": 900, "vessel_count_container": 500,
         "vessel_count_tanker": 300, "share_country_maritime_import": 61.23, "industry_top1": "Machinery"},
        {"portname": "Nowhere", "ISO3": "NLD", "lat": None, "lon": 4, "vessel_count_total": 5}]).encode()
    d = parse.ports(raw)
    assert [x[3] for x in d["ports"]] == ["Big", "Small"] and d["types"][d["ports"][1][5]] == "TANKER"
    assert d["ports"][0][5:] == [0, 61.2, 0, "Machinery"]
    assert model.network({"ports": d})["NLD"]["ports"] == [["Big", 900], ["Small", 10]]


def test_a_grey_zone_is_named_on_each_piece_big_enough():
    from shapely.geometry import box
    g = mapping(shapely.union_all([box(32.6, 46.6, 33.0, 46.7), box(37, 48, 37.3, 48.2), box(36, 49, 36.01, 49.01)]))
    assert len(model.label_points(g, model.GREY_KM2)) == 2                  # the ~1 km² sliver: no name of its own


def test_flags_come_by_alpha2_at_commons_size_and_follow_its_title_normalisation(monkeypatch):
    sparql = {"results": {"bindings": [
        {"iso": {"value": "jp"}, "flag": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/Flag%20of%20Japan.svg"}},
        {"iso": {"value": "US"}, "flag": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/Flag%20of%20the%20United%20States.svg"}},
        {"iso": {"value": "US"}, "flag": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/Old.svg"}}]}}
    commons = {"query": {"normalized": [{"from": "File:Flag of Japan.svg", "to": "File:Flag of Japan.svg"}],
                         "pages": {"1": {"title": "File:Flag of Japan.svg", "imageinfo": [{"thumburl": "https://t/jp.png?utm=1"}]},
                                   "2": {"title": "File:Flag of the United States.svg", "imageinfo": [{"thumburl": "https://t/us.png"}]}}}}
    asked = []

    def get(url, timeout=60):
        asked.append(url)
        if url.startswith(sources.WIKIDATA) and "VALUES" in unquote(url):          # the bodies with bases: NATO's flag
            return json.dumps({"results": {"bindings": [{"iso": {"value": "NATO"}, "flag": {"value":
                    "http://commons.wikimedia.org/wiki/Special:FilePath/Flag%20of%20NATO.svg"}}]}}).encode()
        if url.startswith(sources.WIKIDATA):
            return json.dumps(sparql).encode()
        if url.startswith(sources.COMMONS):
            assert f"iiurlwidth={sources.FLAG_PX}" in url
            return json.dumps(commons).encode()
        return b"PNG:" + url.encode()
    monkeypatch.setattr(sources, "_get", get)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    out = json.loads(sources._flags())
    assert set(out) == {"JP", "US"}                                       # first flag of a code, upper-cased (NATO: no thumb)
    assert base64.b64decode(out["JP"]) == b"PNG:https://t/jp.png"         # tracking query left off
    assert "Old.svg" not in " ".join(asked)


def test_a_row_naming_a_town_then_the_base_places_the_base_not_the_town():
    text = """==China==
{| class="wikitable"
|-
| {{flag|Djibouti}} || [[Djibouti City]]
|[[People's Liberation Army Support Base in Djibouti|People's Liberation Army Support Base]], its first.
|}
==Italy==
{| class="wikitable"
|-
| {{flag|Djibouti}} || [[Djibouti City]] ||[[Italian Military Support Base in Djibouti|National Military Support Base]].
|}
==United States==
{| class="wikitable"
|-
| {{flag|Djibouti}}
| [[Camp Lemonnier]], [[Chabelley Airport|CSL Chabelley]]
| [[Camp Lemonnier]] is the largest U.S. base in Africa, flying the [[MQ-9 Reaper]].
|}"""
    coords = {"Djibouti City": [43.148, 11.594], "People's Liberation Army Support Base in Djibouti": [43.061, 11.587],
              "Camp Lemonnier": [43.149, 11.544], "Chabelley Airport": [43.067, 11.517], "MQ-9 Reaper": [0, 0]}
    d = parse.bases(json.dumps({"text": text, "coords": coords}).encode())
    got = {(b["op"], b["name"], b["lon"]) for b in d["bases"]}
    assert ("CHN", "People's Liberation Army Support Base", 43.061) in got     # the base's own place, not its town's
    assert ("CHN", "Djibouti City", 43.148) not in got
    assert ("ITA", "National Military Support Base", 43.148) in got           # no place of its own: its town's, its name
    assert {("USA", "Camp Lemonnier", 43.149), ("USA", "CSL Chabelley", 43.067)} <= got   # bases listed: all kept


def test_ucdp_names_where_organised_groups_fight_each_district_to_its_busiest_group_and_leaves_drawn_ground():
    import pandas as pd
    import shapely
    from monitor.geo import control
    df = pd.DataFrame({"type_of_violence": [1, 3, 3, 2, 1, 1], "where_prec": [1, 2, 3, 1, 7, 1],
                       "side_a": ["Government of Burkina Faso", "JNIM", "Government of Burkina Faso", "Koglweogo",
                                  "Government of Burkina Faso", "Government of Burkina Faso"],
                       "side_b": ["JNIM", "Civilians", "Civilians", "JNIM", "IS", "XXX854"],
                       "longitude": [-1.5, -1.6, -1.4, -1.5, -1.5, -1.5], "latitude": [13.0] * 6, "iso": ["BFA"] * 6})
    assert parse.groups(df) == [[-1.5, 13.0, "JNIM", "BFA"], [-1.6, 13.0, "JNIM", "BFA"]]   # no state, slip, informal, unnamed
    gangs = pd.DataFrame({"type_of_violence": [2, 2, 3], "where_prec": [1, 2, 1], "iso": ["BRA", "BRA", "BRA"],
                          "side_a": ["Comando Vermelho", "GDE, PCC", "XXX140"], "side_b": ["Família Terror Amapá", "XXX140", "Civilians"],
                          "longitude": [-51.1, -38.5, -43.2], "latitude": [0.03, -3.7, -22.9]})
    assert [g[2] for g in parse.groups(gangs)] == ["Comando Vermelho", "Família Terror Amapá", "GDE", "PCC"]   # both gangs, split
    bfa = control._shapes()["BFA"]
    west, east = (shapely.intersection(bfa, shapely.box(*b)) for b in ((-6, 9, -1, 16), (-1, 9, 3, 16)))
    districts = {"BFA": {"level": "ADM2", "shapes": [shapely.geometry.mapping(west), shapely.geometry.mapping(east)]}}
    d = {"first": "2026-01-01", "last": "2026-10-31",
         "groups": [[-1.5, 13.0, "JNIM", "BFA"], [-1.6, 13.0, "JNIM", "BFA"], [-1.2, 13.0, "IS", "BFA"], [1.0, 12.0, "IS", "BFA"],
                    [35.2, 31.8, "Hamas", "ISR"]]}
    f = control.ucdp_presence(d, districts)
    got = {x["properties"]["holder"]: x["properties"] for x in f}
    assert set(got) == {"JNIM", "IS"} and got["JNIM"]["kind"] == "presence" and got["JNIM"]["claimants"] == ["BFA"]
    assert got["IS"]["rev"] == "EVENTS 2026-01 TO 2026-10" and got["JNIM"]["src"] == "ucdp"   # Israel: not a presence country
    assert {x["properties"]["holder"] for x in control.ucdp_presence(d, districts, drawn=west)} == {"IS"}


def test_atlynx_bases_keep_facts_only_and_drop_former_and_withdrawn_ones():
    js = ('x=[{name:"Camp Lemonnier",nation:"USA",participatingNations:["DJI"],territory:"DJI",lat:11.5436,lon:43.1486,'
          'soldiers:"~4,000",opened:2002,fn:"Africa Hub Base",description:"Their own words, never kept.",status:"All-year round"},'
          '{name:"Base A\\u00e9rienne 188",nation:"FRA",lat:11.533,lon:43.15,fn:"Air base",description:"x"},'
          '{name:"Gao, former French base",nation:"FRA",territory:"MLI",lat:16.2,lon:-0.0,fn:"Former hub",description:"x",former:!0},'
          '{name:"Old Site",nation:"USA",territory:"DJI",lat:11.6,lon:43.1,fn:"x",description:"x",status:"Withdrawn"},'
          '{name:"Cincu",nation:"FRA",participatingNations:["BEL","ROU"],territory:"ROU",lat:45.9,lon:24.8,fn:"Hub",description:"x"},'
          '{name:"UNIFIL HQ",nation:"UN",participatingNations:["FRA"],territory:"UNI",lat:33.12,lon:35.14,fn:"HQ",description:"x"},'
          '{name:"Wake Island Airfield",nation:"USA",territory:"USA",lat:19.2825,lon:166.6367,fn:"Airfield",description:"x"}]')
    rows = parse.atlynx_js(js)
    assert [r["name"] for r in rows][:6] == ["Camp Lemonnier", "Base Aérienne 188", "Gao, former French base", "Old Site", "Cincu", "UNIFIL HQ"]
    assert "description" not in rows[0] and rows[0]["partners"] == ["DJI"] and rows[0]["opened"] == "2002"
    assert rows[2]["former"] and not rows[0]["former"]
    kept = {b["name"]: b for b in model.atlynx_bases(rows)}
    assert set(kept) == {"Camp Lemonnier", "Base Aérienne 188", "Cincu", "UNIFIL HQ", "Wake Island Airfield"}
    assert kept["Wake Island Airfield"]["host"] == "UMI"          # the USA named, but its ground is a territory
    assert kept["Base Aérienne 188"]["host"] == "DJI" and kept["UNIFIL HQ"]["host"] == "LBN"   # placed by its ground
    assert kept["Cincu"]["partners"] == ["BEL"] and kept["Camp Lemonnier"]["partners"] == []   # the host is no partner
    assert kept["UNIFIL HQ"]["o2"] == "@UN" and kept["Cincu"]["o2"] == "FR"


def test_a_countrys_risk_is_the_worst_that_holds():
    from monitor.screens.geo import _risk
    assert _risk({"wh": 2, "regimes": ["a"], "gpr": 99}) == "WAR"
    assert _risk({"wh": 1, "regimes": ["a"]}) == "CONFLICT"
    assert _risk({"war": 2, "wh": None, "deaths": 9, "regimes": [], "us": []}) is None      # it fights abroad only
    assert _risk({"wh": None, "deaths": 2578, "regimes": ["a"]}) == "VIOLENCE"
    assert _risk({"wh": None, "sb": 3859, "deaths": 23723}) == "WAR" and _risk({"wh": None, "sb": 30}) == "CONFLICT"
    assert _risk({"war": None, "regimes": [], "us": [["X", 1]], "gpr": 50}) == "SANCTIONED"
    assert _risk({"regimes": [], "us": [], "gpr": 90.0}) == "TENSE" and _risk({"regimes": [], "us": [], "gpr": 89.9}) is None


def _pb_varint(v):
    out = bytearray()
    while True:
        b, v = v & 0x7F, v >> 7
        out.append(b | (0x80 if v else 0))
        if not v:
            return bytes(out)


def _pb(field, wt, v):
    key = _pb_varint(field << 3 | wt)
    return key + (_pb_varint(v) if wt == 0 else _pb_varint(len(v)) + v)


def test_pmtiles_reads_a_vector_tile_square_back_in_degrees_with_its_properties():
    from monitor.geo import pmtiles
    zz = lambda v: (v << 1) ^ (v >> 31)
    # one square, tile units 0..4096 at z0 = the whole Web Mercator world; clockwise with y down = an exterior ring
    geom = [1 << 3 | 1, zz(1024), zz(1024), 3 << 3 | 2, zz(2048), 0, 0, zz(2048), zz(-2048), 0, 1 << 3 | 7]
    feat = _pb(2, 2, b"".join(_pb_varint(t) for t in (0, 0))) + _pb(3, 0, 3) + _pb(4, 2, b"".join(_pb_varint(g) for g in geom))
    layer = _pb(1, 2, b"zones") + _pb(2, 2, feat) + _pb(3, 2, b"WP_Name") + _pb(4, 2, _pb(1, 2, b"JNIM")) + _pb(5, 0, 4096)
    tile = _pb(3, 2, layer)
    root = _pb_varint(1) + _pb_varint(0) + _pb_varint(1) + _pb_varint(len(tile)) + _pb_varint(1)   # id 0, run 1, len, offset 0 + 1
    head = bytearray(127)
    head[:8] = b"PMTiles\x03"
    struct.pack_into("<11Q", head, 8, 127, len(root), 0, 0, 0, 0, 127 + len(root), len(tile), 1, 1, 1)
    head[97], head[98], head[99], head[100], head[101] = 1, 1, 1, 0, 0
    arc = bytes(head) + root + tile
    assert [pmtiles._zxy(i) for i in range(5)] == [(0, 0, 0), (1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0)]
    (z, x, y, t), = pmtiles.tiles(arc)
    (f,) = pmtiles.decode(t, z, x, y)
    assert f["layer"] == "zones" and f["props"] == {"WP_Name": "JNIM"}
    x0, y0, x1, y1 = f["geometry"].bounds
    assert (round(x0), round(x1)) == (-90, 90) and round(y0, 1) == -round(y1, 1) and y1 > 60   # Mercator: ±66.5°


def test_an_atlynx_zone_keeps_its_drawing_to_tens_of_metres():
    # read at zoom 7 and simplified by 0.01° (~1 km), Beirut's Hezbollah ground grew a spike 600 m past Atlynx's line
    from shapely.geometry import Point, shape
    from monitor.geo import pmtiles
    zz = lambda v: (v << 1) ^ (v >> 31)
    ring = [(1000, 1000), (3000, 1000), (3000, 3000), (2012, 3000), (2012, 3012), (2000, 3012), (2000, 3000), (1000, 3000)]
    geom = [9, zz(ring[0][0]), zz(ring[0][1]), (len(ring) - 1) << 3 | 2]
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        geom += [zz(bx - ax), zz(by - ay)]
    geom.append(15)
    feat = _pb(2, 2, b"".join(_pb_varint(t) for t in (0, 0))) + _pb(3, 0, 3) + _pb(4, 2, b"".join(_pb_varint(g) for g in geom))
    tile = _pb(3, 2, _pb(1, 2, b"zones") + _pb(2, 2, feat) + _pb(3, 2, b"WP_Name") + _pb(4, 2, _pb(1, 2, b"Hezbollah")) + _pb(5, 0, 4096))
    tid = 305834                                                         # zoom 9, x 256, y 255: just north of 0°, 0°
    root = _pb_varint(1) + _pb_varint(tid) + _pb_varint(1) + _pb_varint(len(tile)) + _pb_varint(1)
    head = bytearray(127)
    head[:8] = b"PMTiles\x03"
    struct.pack_into("<11Q", head, 8, 127, len(root), 0, 0, 0, 0, 127 + len(root), len(tile), 1, 1, 1)
    head[97], head[98], head[99], head[100], head[101] = 1, 1, 1, 0, 9
    (f,) = sources._atlynx_archive(bytes(head) + root + tile)
    z, x, y = pmtiles._zxy(tid)
    n, unit = 1 << z, 360 / (1 << z) / 4096
    tip = Point(x * 360 / n - 180 + 2006 * unit, pmtiles.decode(tile, z, x, y)[0]["geometry"].bounds[1])   # the tooth's tip
    assert f["props"] == {"WP_Name": "Hezbollah"} and shape(f["geometry"]).distance(tip) * 111_000 < 60


def test_atlynx_zones_draw_who_holds_ground_never_a_state_on_its_own_and_replace_ours_where_they_cover():
    sq = lambda x, y, d=0.5: {"type": "Polygon", "coordinates": [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]}
    files = {"sahel": [
        {"layer": "sahel_polygons", "props": {"WP_Name": "Mali", "MapTint_3": "MLI", "GENC_3": "MLI"}, "geometry": sq(-6, 14.5)},
        {"layer": "sahel_polygons", "props": {"WP_Name": "JNIM (al-Qaeda)", "MapTint_3": "JNI", "GENC_3": "ALQ"}, "geometry": sq(-1.5, 12)}],
        "me": [{"layer": "me_polygons", "props": {"WP_Name": "Israeli Occupation of Southern Syria", "MapTint_3": "ISR", "GENC_3": "SYR"},
                "geometry": sq(36.0, 32.8, 0.1)},
               {"layer": "me_polygons", "props": {"WP_Name": "Turkish Influence in Northern Syria", "MapTint_3": "SYR", "GENC_3": "TUR"},
                "geometry": sq(37.5, 36.3, 0.3)}],
        "mexico": [{"layer": "mexico_zone", "props": {"groups": "CJNG vs Sinaloa Cartel", "MapTint_3": "MCZ", "GENC_3": "MEX"}, "geometry": sq(-103.5, 20.5)},
                   {"layer": "mexico_influence", "props": {"label": "CJNG", "g": "cjng"}, "geometry": sq(-103, 21)}]}
    out, covered = model.atlynx_zones(files, "2026-12-06")
    by = {a["holder"]: a for a in out}
    assert "Mali" not in by and {"MLI", "BFA", "SYR", "MEX"} <= set(covered)
    ours = lambda c, x, y, d=0.2: {"claimants": [c], "geometry": sq(x, y, d)}
    assert model._around(ours("BFA", -1.4, 12.1), covered, out) is None                # inside JNIM's: gone
    assert shape(model._around(ours("BFA", -4.5, 11), covered, out)["geometry"]).equals(shape(sq(-4.5, 11, 0.2)))   # beside: kept
    half = model._around(ours("BFA", -1.75, 12.1, 0.5), covered, out)                  # half in it: the rest
    rest = shape(half["geometry"])
    assert rest.intersection(shape(sq(-1.5, 12))).area < 1e-9 and abs(rest.area - 0.15) < 1e-6
    assert by["JNIM (al-Qaeda)"]["kind"] == "held" and by["JNIM (al-Qaeda)"]["state"] is None and by["JNIM (al-Qaeda)"]["claimants"] == ["BFA"]
    assert by["Israeli Occupation of Southern Syria"]["state"] == "ISR" and by["Israeli Occupation of Southern Syria"]["claimants"] == ["SYR"]
    assert by["Turkish Influence in Northern Syria"]["state"] == "TUR"
    area_c, _ = model.atlynx_zones({"me": [{"layer": "me_polygons", "geometry": sq(35.2, 31.9, 0.2),
                                            "props": {"WP_Name": "Israel", "MapTint_3": "ISR", "GENC_3": "ARC", "Map_Label": "Area C"}}]})
    assert [(a["name"], a["state"], a["claimants"]) for a in area_c] == [("Area C", "ISR", ["PSE"])]
    assert by["CJNG vs Sinaloa Cartel"]["kind"] == "contested" and by["CJNG"]["kind"] == "presence"
    assert by["CJNG"]["rev"] == "ATLYNX 2026-12-06" and by["CJNG"]["src"] == "atlynx"


def test_a_states_own_ground_drawn_in_another_of_our_countries_is_held_by_that_state(monkeypatch):
    # Atlynx's Somalia reaches over Sool and SSC-Khatumo, which Natural Earth gives Somaliland (ours: SOL): there it is
    # Somalia-held ground, not left in Somaliland's colour
    from shapely.geometry import box
    monkeypatch.setattr(model.control, "_shapes", lambda: {"SOM": box(0, -5, 10, 0), "SOL": box(0, 0, 10, 5)})
    monkeypatch.setattr(model.world, "countries", lambda: {"SOM": {"name": "Somalia"}, "SOL": {"name": "Somaliland"}})
    files = {"s": [{"layer": "somalia_polygons", "props": {"WP_Name": "Somalia", "MapTint_3": "SOM", "GENC_3": "SOM"},
                    "geometry": mapping(box(0, -5, 10, 0).union(box(6, 0, 10, 5)))},
                   {"layer": "somalia_polygons", "props": {"WP_Name": "Somaliland", "MapTint_3": "SOL", "GENC_3": "SOM"},
                    "geometry": mapping(box(0, 0, 6, 5))}]}
    out, _ = model.atlynx_zones(files)
    assert [(a["holder"], a["state"], a["claimants"], a["kind"]) for a in out] == [("Somalia", "SOM", ["SOL"], "held")]
    assert shape(out[0]["geometry"]).equals(box(6, 0, 10, 5))


def test_an_atlynx_code_that_is_also_a_far_countrys_never_makes_it_the_holder():
    sq = {"type": "Polygon", "coordinates": [[[45, 2], [45.5, 2], [45.5, 2.5], [45, 2.5], [45, 2]]]}
    out, _ = model.atlynx_zones({"s": [
        {"layer": "x", "props": {"WP_Name": "Islamic State in Somalia", "MapTint_3": "ISS", "GENC_3": "ISL"}, "geometry": sq},
        {"layer": "x", "props": {"WP_Name": "Somalia", "MapTint_3": "SOM", "GENC_3": "SOM"}, "geometry": sq}]})
    assert [(a["holder"], a["state"]) for a in out] == [("Islamic State in Somalia", None)]


def test_atlynx_names_stay_whole_on_the_map():
    assert model.label("Rapid Support Forces (Sudan)", "atlynx") == "Rapid Support Forces (Sudan)"
    assert model.label("Clan del Golfo (EGC) / ELN (shared)", "atlynx") == "Clan del Golfo (EGC) / ELN"


def test_atlynx_zone_archives_are_read_from_its_own_config_so_a_renamed_file_is_found():
    js = ('mexicoWars:{polygon:(0,a.customBordersUrl)("mexico_dec2026"),iso3:"MEX"},sahel:{polygon:(0,a.customBordersUrl)'
          '("sahel_polygons_dec2026"),border:(0,a.customBordersUrl)("sahel_borders_dec2026")},ru:{polygon:(0,a.customBordersUrl)'
          '("russian_polygons_dec2026")},again:{polygon:(0,a.customBordersUrl)("mexico_dec2026")}')
    assert parse.atlynx_zone_names(js) == ["mexico_dec2026", "sahel_polygons_dec2026"]


def test_atlynx_disputes_name_who_holds_and_who_claims_and_replace_natural_earths_where_they_redraw():
    js = ('b=(0,t.r2Url)("world_disputes_v3.pmtiles"),w=new s.Frontier({id:"world"});"world_disputes_v2.pmtiles":1,'
          'sourceUrl:(0,p.customBordersUrl)("ethiopia_eritrea_disputes_oct2026_v3"),x:(0,h.r2Url)("senkaku.pmtiles")')
    assert parse.atlynx_dispute_names(js) == ["world_disputes_v3", "Custom Borders/ethiopia_eritrea_disputes_oct2026_v3"]
    sq = lambda x, y, d=0.5: {"type": "Polygon", "coordinates": [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]}
    theirs, ground = model.atlynx_zones({"caucasus_disputes": [{"layer": "caucasus_disputes", "geometry": sq(45.3, 39.8, 0.1),
        "props": {"WP_Name": "Jermuk heights", "holder": "AZE", "claimant": "ARM", "GENC_3": "XJH"}}]}, "2026-12-06")
    assert [(a["name"], a["kind"], a["state"], a["claimants"], a["src"]) for a in theirs] == [
        ("Jermuk heights", "held", "AZE", ["ARM"], "atlynx")] and not ground
    ne = lambda name, kind, g: {"name": name, "kind": kind, "src": "naturalearth", "geometry": g}
    out = [ne("Under theirs", "held", sq(45.3, 39.8, 0.1)), ne("Elsewhere", "held", sq(10, 10)),
           ne("Self-ruled", "self", sq(45.3, 39.8, 0.1)), {"name": "Ours", "src": "wikipedia", "geometry": sq(45.3, 39.8, 0.1)}]
    assert [a["name"] for a in model.redrawn(out, theirs)] == ["Elsewhere", "Self-ruled", "Ours"]


def test_the_longer_disputed_list_adds_what_the_curated_one_lacks_and_korea_s_dmz_as_a_buffer_on_each_side():
    sq = lambda x, y, d=0.2: {"type": "Polygon", "coordinates": [[[x, y], [x + d, y], [x + d, y + d], [x, y + d], [x, y]]]}
    unit = lambda name, typ, note, g, sov="South Korea": {"geometry": g, "properties": {
        "BRK_NAME": name, "TYPE": typ, "NOTE_BRK": note, "SOVEREIGNT": sov}}
    beside = [{"name": "Kuril Is.", "geometry": sq(146, 43.5)}]
    ten = world.build_disputed({"features": [
        unit("Korean Demilitarized Zone (south)", "Overlay", "Since 1953 a 2 km buffer south of the line", sq(127, 37.9)),
        unit("UNDOF Zone", "Overlay", "UN Patrolled Zone in Syria", sq(35.9, 33)),
        unit("Kuril Is.", "Disputed", "Admin. by Russia; Claimed by Japan", sq(146, 43.5)),
        unit("Southern Kurils, again", "Disputed", "Admin. by Russia; Claimed by Japan", sq(146.05, 43.55, 0.1)),
        unit("Baykonur", "Lease", "Leased to Russia by Kazakhstan", sq(63, 45.6)),
        unit("Israel", "Disputed", None, sq(35, 31)),
        unit("Bird Island", "Disputed", "Admin. by Venezuela; Claimed by multiple", sq(-63.6, 15.6, 0.01)),
        unit("Paracel Is.", "Geo unit", "Admin. by China; Claimed by Vietnam and Taiwan", sq(111.6, 16.4, 0.05))]}, beside=beside)
    assert [(a["name"], a["kind"], a["holder"], a["claimants"]) for a in ten] == [
        ("Korean Demilitarized Zone (south)", "buffer", None, ["KOR"]), ("Paracel Is.", "held", "CHN", ["VNM", "TWN"])]
    nine = world.build_claims({"features": [{"properties": {}, "geometry": {"type": "LineString", "coordinates": [[109, 18], [108, 15]]}},
                                            {"properties": {}, "geometry": {"type": "LineString", "coordinates": [[117, 10], [119, 13]]}}]})
    (line,) = nine["features"]
    assert line["properties"] == {"name": "China's nine-dash line", "by": "CHN"} and line["geometry"]["type"] == "MultiLineString"


def test_a_breakaway_area_that_is_one_of_our_countries_takes_its_outline_not_the_coarser_one():
    from shapely.geometry import box, mapping, shape
    north, buffer = box(0, 1, 2, 2), box(0, 0.95, 2, 1)             # N. Cyprus and the thin UN buffer zone beside it
    coarse = {"geometry": mapping(box(0, 0.9, 2, 2)), "properties": {"BRK_NAME": "N. Cyprus", "TYPE": "Breakaway",
                                                                     "NOTE_BRK": "Self admin.; Claimed by Cyprus"}}
    (a,) = world.build_disputed({"features": [coarse]}, countries=[north, buffer, box(-5, -5, 5, 0.95)])
    assert shape(a["geometry"]).bounds == (0.0, 1.0, 2.0, 2.0) and a["kind"] == "self"


def test_countries_after_the_deadliest_go_by_risk_holding_stocks_and_the_empty_ones_last_by_name():
    from monitor.screens import geo as screen
    n = lambda name, **k: {"name": name, "deaths": k.get("deaths"), "held": k.get("held"), "univ": k.get("univ"), **k}
    nodes = {"ZZZ": n("Zed"), "AAA": n("Alpha", univ=3), "BBB": n("Bravo", us=[["X", 1]]), "CCC": n("Charlie"),
             "DDD": n("Delta", deaths=0, univ=40), "EEE": n("Echo", deaths=500, wh=1)}
    rows = screen._countries(nodes, held=True)["rows"]
    assert [r["name"] for r in rows] == ["Echo", "Bravo", "Delta", "Alpha", "Charlie", "Zed"]
    assert rows[2]["deaths"] is None                         # none killed reads as none, not as a 0 among the deadly


def test_the_energy_layer_keeps_facts_counts_what_runs_through_each_country_and_serves_lines_and_terminals(tmp_path, monkeypatch):
    assert parse.atlynx_energy_month('let n="2026-11",o=(0,a.r2Url)(`energy/energy_lines_${n}.pmtiles`)') == "2026-11"
    lines = {"P1": {"n": "North Line", "f": "g", "s": "op", "cc": "['DEU', 'POL']", "cap": "55.0", "cu": "bcm/y", "km": "1224",
                    "sy": "2011", "ow": "A [51%]; B [49%]", "acc": "high", "w": "Wiki_Page", "src": "Some field"},
             "P2": {"n": "Oil Line", "f": "o", "s": "pro", "cc": "['DEU']"}}
    lng = {"features": [{"properties": {"n": "Port LNG", "t": "i", "s": "op", "cc": "DEU", "mt": "5"}, "geometry": {"type": "Point", "coordinates": [8.1, 53.5]}}]}
    oil = {"features": [{"properties": {"name": "Es Sider", "country": "Libya", "status": "operating", "h": "LNA", "note": "their words",
                                        "source_label": "x"}, "geometry": {"type": "Point", "coordinates": [18.3, 30.6]}}]}
    e = parse.atlynx_energy(lines, lng, oil)
    assert e["pipes"]["P1"] == {"n": "North Line", "f": "g", "s": "op", "cap": "55.0", "cu": "bcm/y", "km": "1224", "sy": "2011",
                                "ow": "A [51%]; B [49%]", "cc": ["DEU", "POL"]}
    assert e["oil"] == [{"n": "Es Sider", "c": "Libya", "s": "operating", "h": "LNA", "at": [18.3, 30.6]}]   # no note kept
    nodes = {"DEU": {}, "POL": {}}
    e["pipes"] = [{**v, "id": k, "geometry": {"type": "LineString", "coordinates": [[10, 52], [20, 52]]}} for k, v in e["pipes"].items()]
    model.energy(nodes, e)
    assert nodes == {"DEU": {"pipes": [0, 1], "lng": [0, 1]}, "POL": {"pipes": [0, 1]}}      # the proposed one not counted
    monkeypatch.setattr(model.sources, "GEO_DIR", tmp_path)
    model.write_energy({"atlynx_energy": e})
    served = json.loads((tmp_path / "energy_map.json").read_text(encoding="utf-8"))
    assert [f["properties"]["cc"] for f in served["pipes"]["features"]] == ["DEU POL", "DEU"]
    assert [f["properties"]["k"] for f in served["points"]["features"]] == ["lng", "oil"]


def test_the_maps_fills_reach_into_the_sea_each_strip_to_the_nearest_coast_land_borders_kept():
    import shapely
    from shapely.geometry import Point, box, mapping, shape
    w = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": k, "geometry": mapping(b), "properties": {"iso": iso, "mc": 1}}
        for k, (iso, b) in enumerate((("AAA", box(0, 0, 1, 1)), ("BBB", box(1, 0, 2, 1))))]}
    a, b = (shape(f["geometry"]) for f in world.land_fill(w)["features"])
    assert a.contains(Point(0.5, -0.1)) and b.contains(Point(1.5, -0.1))           # the sea beside each, its own
    assert not a.contains(Point(1.5, -0.1)) and not a.contains(Point(0.5, -0.5))   # not its neighbour's, not beyond SEA
    assert shapely.intersection(a, b).area < 1e-6                                  # no overlap: one colour a spot
    assert a.contains(Point(0.99, 0.5)) and b.contains(Point(1.01, 0.5))           # the land border where it was


def test_ucdp_actors_give_each_short_name_its_full_english_one_the_newest_entry_winning():
    import zipfile
    rows = ("ActorId,NameData,NameOrigFull,NameOrigFullEng,NameChange,NewNameFullEng\n"
            "169,CPP,Partido,Communist Party of the Philippines,0,\n"
            "234,IS,x,The Monotheism and Jihad Group,1,\"Islamic State of Iraq, Islamic State\"\n"
            "470,NRF,n/a,National Redemption Front,0,\n"
            "8114,NRF,???,National Resistance Front of Afghanistan,0,\n"
            "772,Comando Vermelho,Comando Vermelho,Comando Vermelho,0,\n"
            "9000,AFF,? ??,,0,\n")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Actor_v26_1.csv", rows.encode("cp1252"))
    assert parse.ucdp_actors(buf.getvalue()) == {"CPP": "Communist Party of the Philippines", "IS": "Islamic State",
                                                 "NRF": "National Resistance Front of Afghanistan"}   # same name, lost: none


def test_a_strip_of_a_country_no_zone_covers_goes_to_the_zone_beside_it_only_when_thin(monkeypatch):
    from shapely.geometry import box, mapping, shape
    monkeypatch.setattr(model.control, "_shapes", lambda: {"AAA": box(0, 0, 10, 10)})
    short = {"kind": "held", "holder": "X", "src": "atlynx", "geometry": mapping(box(0, 0, 9.95, 10))}   # 0.05° short of the border
    half = {"kind": "held", "holder": "Y", "src": "atlynx", "geometry": mapping(box(0, 0, 5, 10))}       # half the country: the rest stays
    got = model.absorb_slivers([short])[0]
    assert shape(got["geometry"]).bounds == (0.0, 0.0, 10.0, 10.0)
    assert shape(model.absorb_slivers([half])[0]["geometry"]).bounds == (0.0, 0.0, 5.0, 10.0)
    holed = {"kind": "presence", "holder": "Z", "src": "atlynx", "geometry": mapping(box(0, 0, 10, 10).difference(box(4, 4, 4.05, 4.03)))}
    assert shape(model.absorb_slivers([holed])[0]["geometry"]).area == pytest.approx(100)   # a small hole (water cut out) filled
    ne = {**short, "src": "naturalearth"}                       # Natural Earth's own area shares our borders: nothing to mend
    assert shape(model.absorb_slivers([ne])[0]["geometry"]).bounds == (0.0, 0.0, 9.95, 10.0)


def test_a_strip_the_reference_draws_as_the_states_own_is_no_sliver(monkeypatch):
    # Mount Lebanon between the coast and Hezbollah's zone is thin, but Atlynx draws it as Lebanon's own ground (a zone
    # named as its country, drawn nothing): it went to Hezbollah, whose ground in Beirut is only the Dahieh
    from shapely.geometry import box, mapping, shape
    monkeypatch.setattr(model.control, "_shapes", lambda: {"AAA": box(0, 0, 10, 10)})
    short = {"kind": "held", "holder": "X", "src": "atlynx", "geometry": mapping(box(0, 0, 9.95, 10))}
    own = {"AAA": box(0, 0, 10, 10).difference(box(0, 0, 9.95, 10))}           # the reference's own drawing of that strip
    assert shape(model.absorb_slivers([short], own)[0]["geometry"]).bounds == (0.0, 0.0, 9.95, 10.0)


def test_a_thin_country_beside_a_zone_is_a_country_not_a_sliver(monkeypatch):
    from shapely.geometry import box, mapping, shape
    monkeypatch.setattr(model.control, "_shapes", lambda: {"AAA": box(0, 0, 10, 10), "BUF": box(10, 0, 10.05, 10)})
    zone = {"kind": "self", "holder": "N", "src": "atlynx", "geometry": mapping(box(0, 0, 10.01, 10))}  # a hair over it
    assert shape(model.absorb_slivers([zone])[0]["geometry"]).bounds == (0.0, 0.0, 10.01, 10.0)    # the buffer zone stays


def test_a_zone_follows_its_countrys_precise_border_neither_short_of_it_nor_over_it(monkeypatch):
    # zones are cut by the coarse countries and drawn ~1 km coarse; the map's fills are precise: a strip of the
    # country's colour ran along the border (Lebanon), or the zone lay over its neighbour (N. Cyprus over Dhekelia)
    from shapely.geometry import Point, box
    monkeypatch.setattr(model.control, "_shapes", lambda: {"AAA": box(0, 0, 10, 10), "BBB": box(10, 0, 20, 10)})
    short = mapping(box(6, 0, 9.995, 10))                       # short of the coarse border at 10
    assert not shape(model.seaward([short])[0]).contains(Point(9.997, 5))       # no precise outlines: as drawn
    world.save_precise(sources.GEO_DIR / world.PRECISE_FILE, {"AAA": box(0, 0, 10.004, 10), "BBB": box(10.004, 0, 20, 10)})
    got = shape(model.seaward([short])[0])
    assert got.contains(Point(10.002, 5)) and not got.contains(Point(10.006, 5))    # to the precise border, not over it
    over = shape(model.seaward([mapping(box(6, 0, 10.003, 10))])[0])               # drawn a hair into BBB
    assert over.contains(Point(10.002, 5)) and not over.contains(Point(10.0045, 5))
    world.save_precise(sources.GEO_DIR / world.PRECISE_FILE, {"AAA": box(0, 0, 9.996, 10), "BBB": box(9.996, 0, 20, 10)})
    spill = shape(model.seaward([mapping(box(6, 0, 10.004, 10))])[0])             # its strip in BBB is BBB's
    assert spill.contains(Point(9.99, 5)) and not spill.contains(Point(9.998, 5))
    assert got.contains(Point(8, -0.03))                         # the sea beside it still its own (the coast is the map's)
    inner = shape(model.seaward([mapping(box(3, 3, 7, 7))])[0])  # far from any border: as drawn
    assert inner.equals(box(3, 3, 7, 7))


def test_a_zone_takes_only_the_sea_nearer_it_than_its_countrys_other_ground(monkeypatch):
    # the Dahieh's sea reached 5 km along Beirut's coast: the port's docks (land to the map's water) were Hezbollah's
    from shapely.geometry import Point, box
    monkeypatch.setattr(model.control, "_shapes", lambda: {"AAA": box(0, 0, 0.1, 0.1)})
    got = shape(model.seaward([mapping(box(0, 0, 0.05, 0.1))])[0])              # the west half; sea to the north
    assert got.contains(Point(0.02, 0.11)) and got.contains(Point(0.045, 0.104))   # off its own coast
    assert not got.contains(Point(0.08, 0.105))                                   # off the east half's coast


def test_a_zone_stops_at_its_countrys_border(monkeypatch):
    # the Houthis' zone went 140 km² into Saudi Arabia, the KNLA's into Thailand: Atlynx draws on its own borders, and
    # a zone's outline crossed ours; only a dispute drawn across countries (Western Sahara) keeps both sides
    from shapely.geometry import Point, box
    monkeypatch.setattr(model.control, "_shapes", lambda: {"AAA": box(0, 0, 10, 10), "BBB": box(10, 0, 20, 10)})
    z = mapping(box(5, 2, 10.5, 8))                                  # 0.5° into BBB: no strip
    cut = shape(model.seaward([z])[0])
    assert cut.contains(Point(9.9, 5)) and not cut.contains(Point(10.2, 5))
    both = shape(model.seaward([z], free=[True])[0])
    assert both.contains(Point(10.2, 5))


def test_no_two_areas_share_ground():
    # 190 pairs overlapped (UCDP's ACTIVE ground on Atlynx's held zones, Colombia's held and shared zones, Crimea in
    # DeepStateMap's occupied ground): every point of the map has one fill — the smaller area wins, ACTIVE gives way
    from shapely.geometry import Point, box
    found = [{"kind": "held"}, {"kind": "contested"}, {"kind": "presence"}]
    gs = [mapping(box(0, 0, 10, 10)), mapping(box(2, 2, 4, 4)), mapping(box(3, 3, 12, 12))]
    out = [shape(g) for g in model.exclusive(found, gs)]
    for i in range(3):
        for j in range(i + 1, 3):
            assert out[i].intersection(out[j]).area < 1e-9
    assert out[1].equals(box(2, 2, 4, 4)) and out[0].contains(Point(5, 5)) and not out[2].contains(Point(5, 5))
    assert out[2].contains(Point(11, 11))
    assert model._kept_on([5, 5], gs[0]) == [5, 5]
    assert shape(gs[2]).difference(box(0, 0, 10, 10)).contains(Point(model._kept_on([5, 5], model.exclusive(found, gs)[2])))


def test_a_breakaway_takes_openstreetmaps_outline_on_its_claimants_ground(monkeypatch):
    # Natural Earth's Transnistria is ~1 km coarse: its line west of the Dniester missed the river by kilometres
    from shapely.geometry import box
    monkeypatch.setattr(model.control, "_shapes", lambda: {"MDA": box(0, 0, 10, 10), "UKR": box(10, 0, 20, 10)})
    monkeypatch.setattr(model.world, "disputed", lambda: [
        {"name": "Transnistria", "kind": "self", "holder": "SELF", "claimants": ["MDA"], "src": "naturalearth",
         "geometry": mapping(box(7, 2, 10, 8))},
        {"name": "Elsewhere", "kind": "self", "holder": "SELF", "claimants": ["MDA"], "src": "naturalearth",
         "geometry": mapping(box(1, 1, 2, 2))}])
    osm = {str(world.OSM_AREAS["Transnistria"]): mapping(box(7.5, 2.5, 12, 7.5))}    # reaching into UKR: its sea, a slip
    got = {a["name"]: shape(a["geometry"]) for a in model.areas({"osm_areas": osm})}
    assert got["Transnistria"].equals(box(7.5, 2.5, 10, 7.5)) and got["Elsewhere"].equals(box(1, 1, 2, 2))
    assert shape([a for a in model.areas({}) if a["name"] == "Transnistria"][0]["geometry"]).equals(box(7, 2, 10, 8))


def test_the_korean_dmz_is_two_km_each_side_of_the_demarcation_line(monkeypatch):
    # Natural Earth's DMZ reached into the North in the west and stopped short of the line in the east; the Armistice
    # draws it 2 km each side of the Military Demarcation Line — our border between the two
    from shapely.geometry import box
    monkeypatch.setattr(model.control, "_shapes", lambda: {"PRK": box(126, 38, 128, 39), "KOR": box(126, 37, 128, 38)})
    ne = {"kind": "buffer", "holder": None, "src": "naturalearth", "geometry": mapping(box(126.5, 37.5, 127.5, 38.6))}
    south = shape(model._dmz({**ne, "name": "Korean Demilitarized Zone (south)", "claimants": ["KOR"]})["geometry"])
    north = shape(model._dmz({**ne, "name": "Korean Demilitarized Zone (north)", "claimants": ["PRK"]})["geometry"])
    assert south.bounds[1] == pytest.approx(38 - 2 / 110.57, abs=1e-3) and south.bounds[3] == pytest.approx(38)
    assert north.bounds[1] == pytest.approx(38) and north.bounds[3] == pytest.approx(38 + 2 / 110.57, abs=1e-3)
    assert south.bounds[0] == pytest.approx(126) and south.bounds[2] == pytest.approx(128)    # the whole line
    assert model._dmz({**ne, "name": "Somewhere"})["geometry"] == ne["geometry"]


def test_a_dispute_named_as_one_of_our_countries_and_lying_in_it_is_that_country(monkeypatch):
    # Natural Earth's 1:10m Gibraltar left half the Rock in Spain's colour beside OpenStreetMap's GIB; Western Sahara,
    # mostly on Morocco's de facto ground, keeps its own outline
    from shapely.geometry import box
    monkeypatch.setattr(model.control, "_shapes", lambda: {"GIB": box(0, 0, 1, 1), "ESH": box(0, 2, 3, 3), "MAR": box(0, 3, 3, 9)})
    monkeypatch.setattr(model.world, "countries", lambda: {"GIB": {"name": "Gibraltar"}, "ESH": {"name": "W. Sahara"}, "MAR": {"name": "Morocco"}})
    gib = {"name": "Gibraltar", "kind": "held", "holder": "GBR", "src": "naturalearth", "geometry": mapping(box(0.2, 0.1, 0.9, 0.6))}
    esh = {"name": "W. Sahara", "kind": "held", "holder": "MAR", "src": "naturalearth", "geometry": mapping(box(0, 2, 3, 6))}
    assert shape(model._as_country(gib)["geometry"]).equals(box(0, 0, 1, 1))
    assert model._as_country(esh) is esh


def test_a_breakaway_named_as_one_of_our_countries_is_that_country():
    # Natural Earth's 1:50m Somaliland reaches the claim at 49° E (Puntland's ground) and spilled over Djibouti; our
    # SOL is the ground it holds
    from shapely.geometry import box
    monkeypatch_shapes = {"SOL": box(0, 0, 5, 5), "SOM": box(0, -5, 10, 0), "DJI": box(-3, 0, 0, 5)}
    import pytest
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(model.control, "_shapes", lambda: monkeypatch_shapes)
        mp.setattr(model.world, "countries", lambda: {"SOL": {"name": "Somaliland"}, "SOM": {"name": "Somalia"}, "DJI": {"name": "Djibouti"}})
        mp.setattr(model.world, "disputed", lambda: [{"name": "Somaliland", "kind": "self", "holder": None, "claimants": ["SOM"],
                                                      "src": "naturalearth", "geometry": mapping(box(-0.5, 0, 9, 5))}])
        (a,) = [a for a in model.areas({}) if a["name"] == "Somaliland"]
        assert shape(a["geometry"]).equals(box(0, 0, 5, 5))
    finally:
        mp.undo()


def test_a_groups_touching_pieces_are_named_once_a_far_one_keeps_its_name():
    sq = lambda x, w=2: {"type": "Polygon", "coordinates": [[[x, 0], [x + w, 0], [x + w, 2], [x, 2], [x, 0]]]}
    a = [{"holder": "CNEB", "fc": 1, "lp": [1, 1], "geometry": sq(0, 1)},        # Colombia's piece, smaller
         {"holder": "CNEB", "fc": 1, "lp": [2, 1], "geometry": sq(1)},           # Peru's, touching
         {"holder": "CNEB", "fc": 1, "lp": [20, 1], "geometry": sq(20)}]         # far away
    out = model.one_label(a)
    assert [x["lp"] for x in out] == [None, [2, 1], [20, 1]]


def test_islamic_states_provinces_are_separate_and_ucdps_is_joins_its_countrys():
    org = lambda n, c=None: model.org({"holder": n, "claimants": [c] if c else []})
    assert org("Islamic State in Greater Sahara", "MLI") == org("IS", "BFA") == "Islamic State – Sahel Province"
    assert org("Islamic State Mozambique", "MOZ") == org("IS", "MOZ") == "Islamic State – Mozambique Province"
    assert org("IS", "AFG") == org("IS", "PAK") == "Islamic State – Khorasan Province"
    assert org("Islamic State – West Africa Province", "NGA") != org("Islamic State in Somalia", "SOM")
    assert org("Islamic State", "IRQ") == org("IS", "SYR") == "Islamic State"
    assert model.org({"name": "JNIM (al-Qaeda)"}) == "JNIM (al-Qaeda)"


def test_sea_borders_keep_borders_and_limits_not_baselines():
    line = lambda t, a="Japan", b=None: {"properties": {"line_type": t, "sovereign1": a, "sovereign2": b},
                                         "geometry": {"type": "LineString", "coordinates": [[130, 30], [131, 31]]}}
    raw = json.dumps({"features": [line("Treaty", "Japan", "South Korea"), line("200 NM"), line("Straight baseline"),
                                   line("Unsettled (maritime)", "China", "Japan"), line("Archipelagic baseline"),
                                   line("Joint regime", "Iceland", "Norway"), line("Connection line")]}).encode()
    assert [(x["k"], x["a"], x["b"]) for x in parse.eez(raw)] == [("s", "Japan", "South Korea"), ("o", "Japan", None),
                                                                  ("d", "China", "Japan"), ("s", "Japan", None)]


def test_a_small_island_joins_the_nearest_country_unless_another_is_nearly_as_near():
    from shapely.geometry import Point, box, shape
    sq = lambda iso, x0: {"type": "Feature", "properties": {"iso": iso},
                          "geometry": {"type": "Polygon", "coordinates": [[[x0, 0], [x0 + 1, 0], [x0 + 1, 1], [x0, 1], [x0, 0]]]}}
    w = {"type": "FeatureCollection", "features": [sq("AAA", 0), sq("BBB", 3)]}
    near_a, between = box(1.5, 0.4, 1.55, 0.45), box(1.98, 0.4, 2.02, 0.45)       # 0.5° off A / halfway: blank
    out = {f["properties"]["iso"]: shape(f["geometry"]) for f in world.land_fill(w, [near_a, between])["features"]}
    assert out["AAA"].contains(Point(1.52, 0.42))
    assert not any(g.contains(Point(2.0, 0.42)) for g in out.values())


def test_borders_are_the_lines_two_countries_share_not_coasts_nor_the_antimeridian_cut():
    from shapely.geometry import shape
    poly = lambda iso, *rings: {"type": "Feature", "properties": {"iso": iso}, "geometry": {"type": "MultiPolygon", "coordinates": [[r] for r in rings]}}
    w = {"type": "FeatureCollection", "features": [
        poly("RUS", [[170, 60], [180, 60], [180, 70], [170, 70], [170, 60]], [[-180, 60], [-175, 60], [-175, 70], [-180, 70], [-180, 60]]),
        poly("USA", [[-175, 60], [-170, 60], [-170, 70], [-175, 70], [-175, 60]])]}
    b = world.land_borders(w)["features"]
    assert [(f["properties"]["a"], f["properties"]["b"]) for f in b] == [("RUS", "USA")]
    assert shape(b[0]["geometry"]).bounds == (-175.0, 60.0, -175.0, 70.0)       # the shared edge only, no 180° seam


def test_a_natural_earth_island_their_dispute_archive_draws_a_little_off_is_theirs():
    from shapely.geometry import box, mapping
    sq = lambda name, g, **k: {"name": name, "kind": "held", "geometry": mapping(g), **k}
    out = [sq("Juan De Nova I.", box(42.70, -17.07, 42.74, -17.04), src="naturalearth"),
           sq("Far away", box(10, 10, 10.1, 10.1), src="naturalearth")]
    theirs = [sq("Juan de Nova Island", box(42.75, -17.06, 42.78, -17.03), module="world_disputes_v3", claimants=["MDG"])]
    assert [a["name"] for a in model.redrawn(out, theirs)] == ["Far away"]


def test_who_holds_ground_beats_whose_it_is_and_one_states_zones_do_not_stack():
    from shapely.geometry import box, mapping, shape
    z = lambda name, g, **k: {"name": name, "kind": "held", "geometry": mapping(g), **k}
    theirs = [z("RSF", box(0, 0, 1, 1), module="sudan", state=None),
              z("Advance", box(5, 0, 7, 1), module="polygons", state="ERI"),
              z("Borderland", box(6, 0, 8, 1), module="disputes", state="ERI"),
              z("Inside", box(5.2, 0.2, 5.8, 0.8), module="disputes", state="ERI"),
              z("Islet", box(9, 0, 9.01, 0.01), module="disputes", state="ERI")]
    kept = model.unstacked(theirs)
    assert [t["name"] for t in kept] == ["RSF", "Advance", "Borderland", "Islet"]   # wholly under the advance: gone
    assert shape(kept[2]["geometry"]).bounds == (7.0, 0.0, 8.0, 1.0)
    out = [z("Abyei", box(0.5, 0, 1.5, 1), src="naturalearth")]
    (abyei,) = model.redrawn(out, kept[:1])
    assert round(shape(abyei["geometry"]).area, 6) == 0.5                        # RSF's half is RSF's


def test_a_remote_atoll_joins_its_country_when_no_other_is_near_and_a_territory_is_no_rival():
    from shapely.geometry import Point, box, shape
    sq = lambda iso, x0, y0=0: {"type": "Feature", "properties": {"iso": iso},
                                "geometry": {"type": "Polygon", "coordinates": [[[x0, y0], [x0 + 1, y0], [x0 + 1, y0 + 1], [x0, y0 + 1], [x0, y0]]]}}
    w = {"type": "FeatureCollection", "features": [sq("AAA", 0), sq("TER", 0, 3), sq("CCC", 20)]}
    atoll, skerry = box(3.5, 0.4, 3.55, 0.45), box(0.4, 2.0, 0.45, 2.05)        # 2.5° off A alone; between A and A's territory
    out = {f["properties"]["iso"]: shape(f["geometry"]) for f in world.land_fill(w, [atoll, skerry], {"TER": "AAA"})["features"]}
    assert out["AAA"].contains(Point(3.52, 0.42)) and any(g.contains(Point(0.42, 2.02)) for g in out.values())


def test_a_group_never_shares_a_neighbours_colour_even_when_its_map_has_used_them_all():
    from shapely.geometry import box, mapping
    g = lambda name, x0: {"name": name, "kind": "held", "hmc": None, "module": "m", "geometry": mapping(box(x0, 0, x0 + 1, 1))}
    out = model.faction_colours([g(f"G{k}", 3 * k) for k in range(model.FACTIONS + 1)] + [g("Beside", 1.05)])
    fc = {a["name"]: a["fc"] for a in out}
    assert fc["Beside"] != fc["G0"]


def _xls_bytes(rows: list[list]) -> bytes:
    """A one-sheet BIFF8 .xls of rows (str → label, float → number, None → blank), for parse._xls / xlrd."""
    import struct
    rec = lambda t, data: struct.pack("<HH", t, len(data)) + data
    bof = lambda kind: rec(0x0809, struct.pack("<HHHHII", 0x0600, kind, 0x0DBB, 0x07CC, 0, 0))
    strings = list(dict.fromkeys(c for r in rows for c in r if isinstance(c, str)))
    sst = b"".join(struct.pack("<HB", len(s), 0) + s.encode("latin-1") for s in strings)
    sst = rec(0x00FC, struct.pack("<II", len(strings), len(strings)) + sst)
    name = b"Sheet1"
    sheet_at = len(bof(0x0005) + rec(0x0085, b"\0" * 6 + bytes([len(name), 0]) + name) + sst + rec(0x000A, b""))
    globals_ = (bof(0x0005) + rec(0x0085, struct.pack("<I", sheet_at) + b"\0\0" + bytes([len(name), 0]) + name)
                + sst + rec(0x000A, b""))
    cells = b""
    for i, r in enumerate(rows):
        for j, c in enumerate(r):
            if isinstance(c, str):
                cells += rec(0x00FD, struct.pack("<HHHI", i, j, 0, strings.index(c)))
            elif c is not None:
                cells += rec(0x0203, struct.pack("<HHHd", i, j, 0, float(c)))
    width = max(len(r) for r in rows)
    sheet = (bof(0x0010) + rec(0x0200, struct.pack("<IIHHH", 0, len(rows), 0, width, 0)) + cells + rec(0x000A, b""))
    return globals_ + sheet


def test_gpr_frame_is_the_whole_monthly_sheet():
    # Excel serials: 2010-01-01, 2015-01-01, 2025-01-01 (the last two years of span beyond gpr()'s 10-year cut)
    raw = _xls_bytes([["month", "GPR", "GPRT", "GPRA", "GPRC_DEU"], [40179.0, 100.0, 1.0, 1.0, 1.0],
                      [45658.0, 120.0, 3.0, 2.0, 3.0], [42005.0, 110.0, 2.0, 2.0, 2.0], [None, 999.0, 9.0, 9.0, 9.0]])
    f = parse.gpr_frame(raw)
    assert f.index.is_monotonic_increasing and len(f) == 3
    assert "GPRC_DEU" in f.columns and list(f["GPR"]) == [100.0, 110.0, 120.0]
    assert len(parse.gpr(raw)["WORLD"]["series"]) == 1                  # gpr() still cuts to the last 10 years


def test_a_country_natural_earth_draws_too_big_takes_its_finer_outline_and_gives_the_rest_to_its_neighbour():
    from shapely.geometry import box, mapping, shape
    f = lambda a3, g: {"type": "Feature", "properties": {"ADM0_A3": a3, "ISO_A3": a3}, "geometry": mapping(g)}
    ne = {"type": "FeatureCollection", "features": [f("FRA", box(0, 0, 2, 2)), f("MCO", box(2, 0, 3, 1)), f("ITA", box(3, 0, 5, 2))]}
    out = {x["properties"]["ADM0_A3"]: shape(x["geometry"]) for x in world.finer(ne, {"MCO": mapping(box(2.6, 0, 3.1, 0.3))})["features"]}
    assert out["MCO"].equals(box(2.6, 0, 3.1, 0.3))
    assert round(out["FRA"].area, 6) == round(4 + 1 - 0.4 * 0.3, 6)        # the rest of the blob is France's (longest border)
    assert round(out["ITA"].area, 6) == round(4 - 0.1 * 0.3, 6)            # and what the outline reaches is Italy's no more
    assert round(sum(g.area for g in out.values()), 6) == round(4 + 1 + 4, 6)


def test_your_book_by_country_names_each_line_and_how_much_of_a_fund_lies_there():
    from monitor.portfolio.meta import exposure_breakdown
    from monitor.screens import geo as screen
    weights = {"AAA.MI": 0.06, "WLD.AS": 0.5, "BBB.DE": 0.44}
    rows = exposure_breakdown(weights, "country", {"AAA.MI": "Italy", "BBB.DE": "Germany"},
                              {"WLD.AS": {"Italy": 0.01, "Germany": 0.03, "United States": 0.96}})
    tot, parts = screen.by_country(rows, weights, {"AAA.MI": "Alpha Bank", "WLD.AS": "World Index ETF"})
    assert tot["ITA"] == pytest.approx(6.5)
    assert parts["ITA"] == [["Alpha Bank", 6.0, None], ["World Index ETF", 0.5, 1.0]]   # the fund: 1 % of it is Italy
    assert parts["DEU"][0] == ["BBB.DE", 44.0, None]                                      # no name: its ticker


ATLYNX_REACH_JS = (
    'COLORS:{uae:"#D4AF37",uaeInfluence:"#E0C773",uaeMinorInfluence:"#EAD79B",iranProxy:"#F9A8BA",sudanArmy:"#B83A3A"},'
    'ARE:{base:[{color:"#D4AF37",label:"United Arab Emirates"},{color:"#E0C773",label:"UAE Influence"},'
    '{color:"#EAD79B",label:"UAE Minor Influence"}]},IRN:{base:[{color:"#F4829B",label:"Iran"},{color:"#F9A8BA",label:"Iranian Proxies"}]},'
    '(0,A.jsx)(a.Layer,{id:"uae-influence-highlight",source:sC,type:"fill","source-layer":sF,filter:["in",["get","MapTint_3"],'
    '["literal",["KEN","TCD"]]],paint:{"fill-color":l.COLORS.uaeInfluence,"fill-opacity":"ARE"===e?.6:0}}),'
    '(0,A.jsx)(a.Layer,{id:"uae-influence-eth",type:"fill","source-layer":h,filter:eR("eth"),paint:{"fill-color":L.COLORS.uaeInfluence}}),'
    '(0,A.jsx)(a.Layer,{id:"mena-stripe-eth",type:"fill","source-layer":h,filter:eR("eri"),paint:{"fill-pattern":"mena-tur-uae"}}),'
    '(0,A.jsx)(a.Layer,{id:"uae-minor-influence",type:"fill","source-layer":u,filter:["==",["get","MapTint_3"],"MAR"],'
    'paint:{"fill-color":L.COLORS.uaeMinorInfluence}}),'
    '(0,s.jsx)(c.Layer,{id:"iran-proxy-hou",type:"fill","source-layer":u,filter:["==",["get","MapTint_3"],"HOU"],'
    'paint:{"fill-color":L.COLORS.iranProxy,"fill-opacity":.7}}),'
    '(0,s.jsx)(c.Layer,{id:"sudan-army",type:"fill",filter:["==",["get","MapTint_3"],"SDN"],paint:{"fill-color":L.COLORS.sudanArmy}}),'
    '"CHINA_INFLUENCE_STATES",0,["LAO","KHM"],"CHINA_TREATY_ALLY_STATES",0,["PRK"],'
    'let t5=[{id:"saf-eri",a:"SDN",b:"ERI",kind:"allied",map:!0,fromA:"Their words",text:"Their words, never kept."}];'
    'let r=[{id:"badr-camp",name:"Camp A",place:"Their words",at:[44.601,34.047],kind:"depot",precision:"base",'
    'groups:[{group:"badr",brigades:[]},{group:"kh",brigades:["pmf45"]}],lastReported:"2026-07-29",status:"Their words",events:["x"]},'
    '{id:"x-crossing",name:"Crossing \\u2019B",place:"x",at:[45.9,33.5],kind:"crossing",precision:"area",groups:[{group:"kh",brigades:[]}],'
    'lastReported:"2026-05-01",status:"x"}];e.s(["MILITIA_SITES",0,r],1);'
    'let s=[{id:"badr",short:"Badr",name:"Badr Organization",tier:1,about:"Their words"},{id:"kh",short:"KH",name:"Kataib Hezbollah",tier:1,about:"x"}];')


def test_atlynx_reach_keeps_who_influences_whom_ties_and_militia_sites_never_their_words():
    # the Atlynx map's layers: a state's influence / proxies by its legend colour over country and zone codes; pairs of
    # sides; the Iran-backed militias' sites in Iraq — names, places, kinds, dates; their descriptions never kept
    r = parse.atlynx_reach(ATLYNX_REACH_JS)
    assert sorted(map(tuple, ((by, kind, tuple(sorted(c))) for by, kind, c in r["inf"]))) == [
        ("ARE", "influence", ("ETH", "KEN", "TCD")), ("ARE", "minor influence", ("MAR",)), ("CHN", "influence", ("KHM", "LAO")),
        ("CHN", "treaty ally", ("PRK",)), ("IRN", "proxy", ("HOU",))]     # the stripe pattern and a state's own colour: no reach
    assert r["ties"] == [["SDN", "ERI", "allied"]]
    assert r["sites"] == {"by": "IRN", "in": "IRQ", "rows": [[44.601, 34.047, "depot", "base", ["badr", "kh"], "Camp A", "2026-07-29"],
                                                            [45.9, 33.5, "crossing", "area", ["kh"], "Crossing ’B", "2026-05-01"]]}
    assert r["groups"] == {"badr": ["Badr", "Badr Organization", 1], "kh": ["KH", "Kataib Hezbollah", 1]}
    assert "Their words" not in json.dumps(r, ensure_ascii=False)


def test_reach_names_each_code_as_our_country_or_the_group_drawn_and_drops_what_is_not_drawn():
    # a code is one of our countries, else an Atlynx zone's MapTint_3 → the group drawn there (its org, as the map
    # keys a group); a zone not drawn, or a code nothing knows, reaches nothing
    zones = {"sudan": [{"props": {"MapTint_3": "RSF", "WP_Name": "Rapid Support Forces (Sudan)"}}],
             "yemen": [{"props": {"MapTint_3": "HOU", "WP_Name": "Houthis"}}],
             "myanmar": [{"props": {"MapTint_3": "KIA", "WP_Name": "Kaching Independence Army"}}],
             "x": [{"props": {"MapTint_3": "ZZZ", "WP_Name": "Not drawn"}}]}
    found = [{"holder": "Rapid Support Forces (Sudan)", "org": "Rapid Support Forces (Sudan)"},
             {"holder": "Houthis", "org": "Houthis"}, {"holder": "Kachin Independence Army", "org": "Kachin Independence Army"}]
    r = {"inf": [["ARE", "influence", ["KEN", "RSF", "ZZZ"]], ["IRN", "proxy", ["HOU", "KIA"]], ["QQQ", "proxy", ["KEN"]]],
         "ties": [["SDN", "ERI", "allied"], ["RSF", "ETH", "reported"], ["QQQ", "ETH", "allied"]]}
    assert model.reach(r, zones, found) == {
        "inf": {"ARE": [["influence", ["KEN", "Rapid Support Forces (Sudan)"]]], "IRN": [["proxy", ["Houthis", "Kachin Independence Army"]]]},
        "ties": [["SDN", "ERI", "allied"], ["Rapid Support Forces (Sudan)", "ETH", "reported"]]}
    assert model.reach({}, {}, []) == {"inf": {}, "ties": []}


def test_the_militia_sites_are_counted_on_the_backer_and_the_host_by_group():
    sites = {"by": "IRN", "in": "IRQ", "rows": [[44.6, 34.0, "depot", "base", ["badr", "kh"], "A", "2026-07-29"],
                                                 [45.9, 33.5, "crossing", "area", ["kh"], "B", "2026-05-01"]]}
    groups = {"badr": ["Badr", "Badr Organization", 1], "kh": ["KH", "Kataib Hezbollah", 1]}
    assert model.site_counts(sites, groups) == {"IRN": [["KH", 2], ["Badr", 1]], "IRQ": [["KH", 2], ["Badr", 1]]}
    assert model.site_counts({}, {}) == {}


def test_the_tuis_control_says_what_the_cursors_country_reaches_and_what_reaches_it():
    from monitor.tui import panels
    m = {"pick": "CONTROL", "areas": [], "reach": {"inf": {"SAU": [["influence", ["SDN", "EGY"]]], "IRN": [["proxy", ["Houthis"]]]},
                                                   "ties": [["SDN", "ERI", "allied"]]},
         "nodes": {"SDN": {"name": "Sudan"}, "SAU": {"name": "Saudi Arabia"}, "ERI": {"name": "Eritrea"}, "EGY": {"name": "Egypt"},
                   "IRN": {"name": "Iran", "ms": [["KH", 2], ["Badr", 1]]}}}

    class Ui:
        cur = "SDN"

        def pick_of(self, p):
            return None

        def follow_key(self, p):
            return self.cur

        def map_raster(self, *a):          # no picture: the list alone
            return None
    ui = Ui()
    text = "\n".join("".join(s[0] for s in ln) for ln in panels.map_lines(m, 100, ui))
    assert "SDN ALLIED: Eritrea" in text and "SDN INFLUENCE OF: Saudi Arabia" in text
    ui.cur = "IRN"
    text = "\n".join("".join(s[0] for s in ln) for ln in panels.map_lines(m, 100, ui))
    assert "IRN PROXY: Houthis" in text and "IRN MILITIA SITES: KH 2 · Badr 1" in text
    ui.cur = "EGY"
    assert "INFLUENCE OF: Saudi Arabia" in "\n".join("".join(s[0] for s in ln) for ln in panels.map_lines(m, 100, ui))


def test_a_backed_breakaway_names_its_backer_on_its_node():
    """N. Cyprus is Turkey's (world.BACKER): its node carries `bk`, so the map tints it in Turkey's reach and its card
    says BACKED BY (the owner, 2026-12-08: "how is northern cyprus not under turkish influence")."""
    from monitor.screens import geo as screen
    nodes = screen._nodes({"nodes": {"CYN": {"name": "N. Cyprus", "align": "NONE", "blocs": []},
                                     "CYP": {"name": "Cyprus", "align": "WESTERN", "blocs": ["EU"]}}}, {})
    assert nodes["CYN"]["bk"] == "TUR" and nodes["CYP"].get("bk") is None


def test_the_tui_names_a_breakaways_backer_both_ways():
    """N. Cyprus BACKED BY Turkey on its row, Turkey IT BACKS N. Cyprus on its own (web map.js withBacks)."""
    from monitor.tui.panels import reach_lines
    p = {"reach": {}, "nodes": {"TUR": {"name": "Turkey"}, "CYN": {"name": "N. Cyprus", "bk": "TUR"}, "CYP": {"name": "Cyprus"}}}
    assert reach_lines(p, "CYN") == ["CYN BACKED BY: Turkey"]
    assert reach_lines(p, "TUR") == ["TUR IT BACKS: N. Cyprus"]
    assert reach_lines(p, "CYP") == []
