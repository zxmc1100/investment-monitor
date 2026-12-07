"""The map's precise countries: shared out from a precise source, then cut into vector tiles."""
import pytest
import shapely
import shapely.affinity
from shapely.geometry import Point, box

from monitor.geo import pmtiles, tiles, world


def test_a_precise_source_keeps_its_borders_and_natural_earths_lines_only_split_one_of_its_countries():
    # Natural Earth: A drawn 0.04° into B (its error on a border), A split into A and its breakaway N, R holding a thick
    # piece of B de facto (Crimea), an atoll X the source lacks
    units = {"AAA": box(0, 0, 2.04, 2), "NNN": box(0, 2, 2, 3), "BBB": box(2.04, 0, 4, 2.5), "RRR": box(4, 0, 6, 3).union(box(2, 2.5, 4, 3)),
             "XXX": box(9, 9, 9.1, 9.1)}
    groups = {"A": box(0, 0, 2, 3.05).union(box(0.5, -1, 0.6, -0.9)),      # A and N together, and an island
              "B": box(2, 0, 4, 3), "R": box(4, 0, 6, 3)}
    out = world.precise(units, groups, held=[("RRR", box(2, 2.5, 4, 3))])       # a dispute: R holds it
    assert out["BBB"].contains(Point(2.02, 1)) and out["BBB"].bounds[0] == 2     # the source's border, not Natural Earth's
    assert out["RRR"].contains(Point(3, 2.75))                             # de facto: Natural Earth's
    assert out["AAA"].contains(Point(1, 1)) and out["AAA"].contains(Point(0.55, -0.95))   # its island whole
    assert out["NNN"].contains(Point(1, 2.5)) and out["NNN"].contains(Point(1, 3.02))     # past Natural Earth: nearest
    assert out["AAA"].intersection(out["NNN"]).area == 0
    assert out["XXX"].equals(units["XXX"])
    # an enclave far smaller than the mapping's rough copy: its own, not the country round it (the Vatican)
    out = world.precise({"ITA": box(0, 0, 1, 1), "VAT": box(0.5, 0.5, 0.504, 0.504)},
                        {"ITA": box(0, 0, 1, 1).difference(box(0.501, 0.501, 0.505, 0.505)), "VAT": box(0.501, 0.501, 0.505, 0.505)})
    assert out["VAT"].equals(box(0.501, 0.501, 0.505, 0.505)) and out["ITA"].intersection(out["VAT"]).area == 0


def test_tiles_draw_the_shapes_back_and_a_countrys_inside_is_one_square_kept_once(tmp_path):
    a, line = box(0, 0, 30, 30), shapely.LineString([(30, 0), (30, 30)])
    layers = {"land": [(tiles.mercator(a), {"iso": "AAA", "mc": 3}, 7)], "borders": [(tiles.mercator(line), {"a": "AAA", "b": "BBB"}, None)]}
    got = list(tiles.pyramid(layers, maxzoom=5))
    (z0,) = [t for z, x, y, t in got if z == 0]
    feats = pmtiles.decode(z0, 0, 0, 0)
    land = [f for f in feats if f["layer"] == "land"][0]
    assert land["props"] == {"iso": "AAA", "mc": 3}
    assert land["geometry"].hausdorff_distance(a) < 360 / 4096            # within a unit at zoom 0
    assert [f["props"] for f in feats if f["layer"] == "borders"] == [{"a": "AAA", "b": "BBB"}]
    inner = [t for z, x, y, t in got if z == 5 and (x, y) == (17, 14)]    # wholly inside at zoom 5
    assert len(inner) == 1 and pmtiles.decode(inner[0], 5, 17, 14)[0]["props"]["iso"] == "AAA"
    f = tmp_path / "t.sqlite"
    assert tiles.write(f, iter(got)) == len(got)
    import gzip
    assert gzip.decompress(tiles.read(f, 0, 0, 0)) == z0 and tiles.read(f, 0, 0, 1) is None


def test_geopackage_rows_read_with_or_without_an_envelope(tmp_path):
    import sqlite3
    import struct
    f = tmp_path / "g.gpkg"
    db = sqlite3.connect(f)
    db.execute("CREATE TABLE globalADM0 (shapeGroup TEXT, geom BLOB)")
    plain = b"GP\x00\x01" + struct.pack("<i", 4326) + shapely.to_wkb(box(0, 0, 1, 1))
    env = b"GP\x00\x03" + struct.pack("<i", 4326) + struct.pack("<4d", 2, 3, 0, 1) + shapely.to_wkb(box(2, 0, 3, 1))
    db.executemany("INSERT INTO globalADM0 VALUES (?, ?)", [("AAA", plain), ("BBB", env), ("BBB", plain)])
    db.commit()
    db.close()
    got = world.cgaz(f)
    assert got["AAA"].equals(box(0, 0, 1, 1)) and got["BBB"].area == 2


def test_the_precise_fill_is_the_precise_ground_and_the_coarse_fills_sea_beside_it():
    fills = {"features": [{"properties": {"iso": "AAA"}, "geometry": box(-0.2, -0.2, 1.05, 1.2).__geo_interface__},   # reaches 0.05 into B
                          {"properties": {"iso": "BBB"}, "geometry": box(1.05, -0.2, 2.2, 1.2).__geo_interface__}]}
    out = world.precise_fill({"AAA": box(0, 0, 1, 1), "BBB": box(1, 0, 2, 1)}, fills)
    assert out["BBB"].contains(Point(1.02, 0.5)) and not out["AAA"].contains(Point(1.02, 0.5))   # the precise border
    assert out["AAA"].contains(Point(-0.1, 0.5)) and out["AAA"].intersection(out["BBB"]).area < 1e-12


def _drawn(tile: bytes, layer: str = "land") -> list[list]:
    """The rings of a layer's polygons as a map reads them (tile units)."""
    out = []
    for f, _, lay in pmtiles._fields(tile):
        if f != 3:
            continue
        name, feats = "", []
        for g, _, v in pmtiles._fields(lay):
            if g == 1:
                name = v.decode("utf-8")
            elif g == 2:
                feats.append(v)
        for feat in feats if name == layer else []:
            geom = [pmtiles._packed(v) for g, _, v in pmtiles._fields(feat) if g == 4]
            out += [r for r in pmtiles._rings(geom[0]) if len(r) >= 3]
    return out


def test_a_shape_crossing_itself_is_mended_before_it_is_cut_never_drawn_inside_out():
    # an outline that crosses itself (a precise source's slip): cut by a tile's square as it is, it came back inside
    # out — the square less the country — and China was drawn as open sea
    g = shapely.Polygon([(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.3, 1.0), (0.3, 0.2), (0.31, 0.2), (0.31, 1.2), (0.0, 1.0)])
    world_units = shapely.affinity.affine_transform(g, [0.25, 0, 0, 0.2, 0.5, 0.5])
    true = shapely.make_valid(world_units)
    for z, x, y, t in tiles.pyramid({"land": [(world_units, {"iso": "AAA"}, 1)]}, maxzoom=4):
        n, b = 1 << z, tiles.BUF / tiles.EXTENT
        want = true.intersection(box((x - b) / n, (y - b) / n, (x + 1 + b) / n, (y + 1 + b) / n)).area * (n * tiles.EXTENT) ** 2
        got = sum(pmtiles._signed(r) for r in _drawn(t))
        assert abs(got - want) <= 0.02 * want + 4 * tiles.EXTENT, (z, x, y, got, want)


def test_a_tiles_rings_never_cross_themselves():
    # a narrow bay rounds shut at a coarse zoom: the rounded ring crossed itself and the map drew a stray triangle
    # (Monaco's sea strip)
    bay = shapely.Polygon([(0, 0), (1, 0), (1, 1), (0.5004, 1), (0.5004, 0.3), (0.5, 0.3), (0.5, 1), (0, 1)])
    world_units = shapely.affinity.affine_transform(bay, [0.01, 0, 0, 0.01, 0.5, 0.5])
    got = list(tiles.pyramid({"land": [(world_units, {"iso": "AAA"}, 1)]}, maxzoom=8))
    rings = [r for z, x, y, t in got for r in _drawn(t)]
    assert rings and all(shapely.Polygon(r).is_valid for r in rings)


def test_the_sea_and_coast_by_a_land_border_go_to_the_nearer_precise_coast():
    # the coarse fills give the sea to coast points 5 km apart: Monaco's reached along France's coast (on real land
    # the precise outline leaves out, the map showed Monaco's colour in France)
    aaa, bbb = box(0, 0, 0.01, 0.01), box(0.01, 0, 0.05, 0.01)            # the coast along y = 0, the sea below
    fills = {"features": [{"properties": {"iso": "AAA"}, "geometry": box(-0.01, -0.01, 0.025, 0.01).__geo_interface__},
                          {"properties": {"iso": "BBB"}, "geometry": box(0.025, -0.01, 0.06, 0.01).__geo_interface__}]}
    out = world.precise_fill({"AAA": aaa, "BBB": bbb}, fills)
    assert out["BBB"].contains(Point(0.02, -0.001)) and not out["AAA"].contains(Point(0.02, -0.001))
    assert out["AAA"].contains(Point(0.005, -0.001)) and out["AAA"].contains(Point(-0.005, -0.005))   # its own sea stays
    assert out["AAA"].intersection(out["BBB"]).area < 1e-12
    assert abs(shapely.union_all(list(out.values())).area - box(-0.01, -0.01, 0.06, 0.01).area) < 1e-9   # nothing lost


def test_an_osm_relation_is_its_outer_rings_less_its_inner_ones_from_ways_in_any_order():
    way = lambda role, pts: {"type": "way", "role": role, "geometry": [{"lon": x, "lat": y} for x, y in pts]}
    rel = {"type": "relation", "id": 7, "members": [
        way("outer", [(0, 0), (4, 0), (4, 4)]), way("outer", [(0, 0), (0, 4), (4, 4)]),        # one ring, two ways
        way("inner", [(1, 1), (2, 1), (2, 2), (1, 2), (1, 1)]),
        {"type": "node", "role": "admin_centre", "lat": 3, "lon": 3}]}
    got = world.osm_relations({"elements": [rel]})
    assert set(got) == {7} and got[7].area == pytest.approx(16 - 1)


def test_osm_outlines_replace_natural_earths_units_on_one_island_the_rest_its_remaining_unit():
    # Cyprus is one country in the precise source; Natural Earth's lines between the north, the UN buffer zone and the
    # British bases are ~1 km coarse: OpenStreetMap's are drawn on the ground
    units = {"CYP": box(0, 0, 10, 5), "CYN": box(0, 5.5, 10, 10), "CNM": box(0, 5, 10, 5.5), "TUR": box(20, 0, 30, 10)}
    osm = {1: box(0, 5.8, 10, 12),           # the north (its sea too)
           2: box(0, 5.2, 10, 5.9)}          # the buffer zone, overlapping the north's line a little: the zone's
    got = world.with_osm(units, osm, {"CYN": (1, None), "CNM": (2, None)}, first=("CNM", "CYN"))
    assert got["CNM"].equals(box(0, 5.2, 10, 5.9)) and got["CYN"].equals(box(0, 5.9, 10, 12))
    assert got["CYP"].equals(box(0, 0, 10, 5.2))           # Natural Earth's buffer zone below OSM's: the south's
    assert got["TUR"] is units["TUR"]
    split = world.with_osm(units, {3: shapely.union(box(0, 6, 2, 7), box(8, 6, 10, 7))}, {"CYN": (3, (-1, 5))})
    assert split["CYN"].equals(box(0, 6, 2, 7))                                        # one relation, two units by longitude


GLORIOSO = "MULTIPOLYGON (((47.2978592 -11.5930506, 47.2982025 -11.5928824, 47.2982025 -11.5933869, 47.2978592 -11.5930506)), ((47.3000908 -11.5695073, 47.3088455 -11.5774113, 47.3098755 -11.5794293, 47.3093605 -11.5826245, 47.3031807 -11.589351, 47.2995758 -11.5901918, 47.2978592 -11.5900237, 47.2896194 -11.5858196, 47.2887611 -11.583129, 47.2865295 -11.5812792, 47.2848129 -11.5767386, 47.2858429 -11.5737116, 47.2894478 -11.5706845, 47.2954559 -11.5681619, 47.3000908 -11.5695073)), ((47.3316765 -11.5710208, 47.3313332 -11.5716935, 47.3309898 -11.5713572, 47.3316765 -11.5710208)), ((47.3778534 -11.5249377, 47.3773384 -11.5246013, 47.3778534 -11.5242649, 47.3778534 -11.5249377)), ((47.3768234 -11.5193871, 47.3756218 -11.5173686, 47.3728752 -11.516864, 47.3776817 -11.5146773, 47.37957 -11.5151819, 47.3768234 -11.5193871)))"


def test_a_shape_rounding_folds_is_snapped_whole_never_refused():
    # Glorioso Islands as Atlynx draws them: rounded to the grid, an islet collapsed to too few points and repairing the
    # result refused ("Overlay input is mixed-dimension") — the whole disputes archive was lost
    g = world._geojson(shapely.from_wkt(GLORIOSO), nd=3)
    assert g is not None and shapely.geometry.shape(g).is_valid and shapely.geometry.shape(g).area > 0


def test_what_the_map_draws_over_the_tiles_keeps_four_decimals_the_build_files_three():
    sq = box(10.00012, 0, 10.0006, 0.0004)
    assert shapely.geometry.shape(world._geojson(sq)).bounds[0] == 10.0001          # ~11 m: a zone, a front
    assert world._geojson(sq, nd=world.ND) is None                                  # world.json's 3 decimals: gone


def test_the_coast_by_a_border_is_shared_out_alike_when_the_fast_cut_refuses_a_shape(monkeypatch):
    # GEOS's clip_by_rect refused a precise outline ("Invalid number of points in LinearRing found 3") 25 minutes into
    # geo map: the exact intersection takes over
    aaa, bbb = box(0, 0, 0.01, 0.01), box(0.01, 0, 0.05, 0.01)
    fills = {"features": [{"properties": {"iso": "AAA"}, "geometry": box(-0.01, -0.01, 0.025, 0.01).__geo_interface__},
                          {"properties": {"iso": "BBB"}, "geometry": box(0.025, -0.01, 0.06, 0.01).__geo_interface__}]}
    want = world.precise_fill({"AAA": aaa, "BBB": bbb}, fills)

    def refuse(*a, **k):
        raise shapely.errors.GEOSException("IllegalArgumentException: Invalid number of points in LinearRing found 3")
    monkeypatch.setattr(shapely, "clip_by_rect", refuse)
    got = world.precise_fill({"AAA": aaa, "BBB": bbb}, fills)
    assert all(got[k].symmetric_difference(want[k]).area < 1e-12 for k in want)


def test_a_part_rounding_emptied_is_left_out_of_a_tile():
    # geo map failed at z9: snapping a tile to whole units left an empty polygon / line among the parts
    # ("boolean index did not match indexed array along axis 0; size of axis is 0")
    polys = shapely.GeometryCollection([shapely.Polygon(), box(0, 0, 10, 10)])
    lines = shapely.GeometryCollection([shapely.LineString(), shapely.LineString([(0, 0), (5, 5)])])
    assert len(tiles._paths(polys, 3)) == 1
    assert len(tiles._paths(lines, 2)) == 1


def test_the_precise_ground_reads_back_whole_or_by_country(tmp_path):
    f = tmp_path / "precise.sqlite"
    world.save_precise(f, {"AAA": box(0, 0, 1, 1), "BBB": box(1, 0, 2, 1)})
    assert set(world.load_precise(f)) == {"AAA", "BBB"}                # `geo tiles` reads it all
    assert set(world.load_precise(f, ["BBB", "CCC"])) == {"BBB"}
    assert world.load_precise(f, []) == {} and world.load_precise(tmp_path / "none.sqlite") == {}


def test_a_mended_shape_nested_in_a_collection_is_drawn_whole():
    # make_valid gave China as a GeometryCollection holding a MultiPolygon (and a stray line): the mainland, one level
    # down, was skipped and z3's eastern China tile came out as open sea
    g = shapely.GeometryCollection([shapely.MultiPolygon([box(0, 0, 10, 10), box(20, 0, 30, 10)]), shapely.LineString([(0, 0), (5, 5)])])
    assert len(tiles._paths(g, 3)) == 2
    assert len(tiles._paths(g, 2)) == 1


# a Voronoi union and the sea by Monaco's west border end (Cap d'Ail), full precision (rounded, GEOS gets it right)
MONACO_CELLS = (
    "01060000000B00000001030000000200000021000000347ECCA0068D1D40111AC1C6F5D74540347ECCA0068D1D408E8408A101E1454085F1"
    "2784C5921D40B28AD92D00DF4540A07CE0FE65A51D40CB9715853EDD454029881F759BA71D40511E02C1A7DD4540CDDF7DD446A91D403DB8"
    "25725EDD454069C338F555A71D4054E75E5DEBDC4540622517EF98A71D4057E16EFFEBDC454071FB2F726DA91D409622806458DD4540A4F5"
    "CBD29AA91D40C274BBC751DD4540EB5ED313E4A71D40AD45C847ECDC45406A5B68EB25A81D4026F95498ECDC45402262D3FDC3A91D403903"
    "8B734CDD45400832D161F4A91D4034E7AE7F46DD45402B80DD0473A81D401D599156EDDC45403674BA31B2A81D4003670313EDDC45407937"
    "95D520AA1D4025CCAACC41DD4540C365E6FFC9AA1D40984E136530DD45403E8C2019DDAA1D40B4DDA3E72CDD4540E60264A2EDAA1D4037B5"
    "47C72ADD45403677EDA64EAB1D406B8AAA9920DD4540CE6F53AE5DAB1D4002D717561FDD4540AE7573E8B2AB1D407AA2903117DD4540AC47"
    "D9151DAC1D40A5F8AC2F0FDD45405AB9A3BD2AAC1D40901F62660EDD45409EBD65952DAC1D40561880D80BDD454075BFD5CC2FAC1D4010FD"
    "1AFFFCDC45401DE75A4530AC1D4005BCA3F0F8DC45406567FC792FAC1D40822BDD4AF2DC45406EDE90B83BAC1D4037C53693E8DC4540FA42"
    "996C39AC1D4053F0385CD3DC4540F0A140DF64BC1D40111AC1C6F5D74540347ECCA0068D1D40111AC1C6F5D7454005000000FCFED8BE3FA5"
    "1D40FFE2D0FE36DD45406E33419552A51D405264A0E53ADD454038EFCA27DC921D402C4E9A45F8DE45406B174295F0921D40BDF68FFCF0DE"
    "4540FCFED8BE3FA51D40FFE2D0FE36DD454001030000000100000005000000B3ADBBC346BA1D40F8CC54B80FE04540C0C629E98AB91D402A"
    "3C98BB96DF4540B88F8C2056B91D404EDF647894DF45405DF567D32BBA1D409792EC2F1EE04540B3ADBBC346BA1D40F8CC54B80FE0454001"
    "030000000100000019000000C9E22249F3C01D4051F05F5D08E04540682FC35B43C11D404938D86814E04540C043F8657DC11D40E67E29DD"
    "1FE0454069278A4BAFC11D40DA7BF7D32CE045400D84B97103C21D404B1441074AE0454039F625562FC21D40FD0B89C05EE04540A6392F28"
    "52C21D4039F6F8D575E0454059F882CC6BC21D403FE604358FE045409FE0E15A7CC21D404B37EEF5AAE045403FFFBD6C9EC21D4051CE9220"
    "35E145407C7DAD4B8DD01D4051CE922035E145407C7DAD4B8DD01D4083E1F81D9FDD454074BE4D97F7C61D406BD578E558DF454013927BEA"
    "0DC51D405A60C895B8DF454029FC2E7DD8C41D4089FA112EBBDF4540C7398BDFA3C41D40BF447569BEDF4540EF7685082FC41D4083CBEA17"
    "C4DF4540D9FEB5E105C41D407D22CBC2C6DF4540C1468BDAD8C31D40158949F4C8DF4540C291EBEA75C31D4060EDF05DCCDF4540D92CE1F9"
    "39C31D40E7B885B0CFDF45405D1A8013B6C21D40ACE35C5DD4DF4540C242CAF19BC21D40885B283DD6DF45405D16E9E6F8C11D404BFEC076"
    "DCDF4540C9E22249F3C01D4051F05F5D08E045400103000000010000000C0000009BEAA24DD2B91D40EB44E53799DF4540A41F8280B4B91D"
    "40D341B33398DF4540761D41F95EBA1D40F84A466406E04540AED3F7895FBA1D40A7B57E2F06E0454041F5A8C784BB1D40C95E9F19DADF45"
    "4073CA369607BC1D40B7A2222FBCDF45407EA203A3E7BB1D4056318E0EB9DF454024F5BBD077BB1D40064E293EB1DF4540C86F35A5E9BA1D"
    "4022D21292AADF4540BE6A0615B5BA1D40C42DBB08A6DF454022F0B02649BA1D40DA6BCCF79EDF45409BEAA24DD2B91D40EB44E53799DF45"
    "4001030000000100000006000000CCD3145C07BE1D4032763F5D13E04540505501D51FBE1D403DCF742508E04540175BA8F332BF1D4065B0"
    "5C6CDADF45406113592884BE1D404865F400D6DF4540CCD3145C07BE1D4024D19728D1DF4540CCD3145C07BE1D4032763F5D13E045400103"
    "000000010000000D0000000BAC5DBBEFBC1D402D404B5B69E04540C3ABD7C1E5BC1D40AFDBB3A66CE04540B117DD5207C01D404CEC2C51E8"
    "DF45408B019B37E6BF1D40CB13BC61E1DF4540E0CACFEA5CBD1D40C2A33D3D4DE04540CA7EF282A9BD1D40B9D75E1534E04540B03AE2F4BA"
    "BF1D4081E7CB76DCDF454072DAC04C73BF1D402D86AD01DCDF4540753C0D37FCBD1D40C73464541AE0454038D73043E3BD1D40A39E65EA20"
    "E0454038D73043E3BD1D4006A36FB4CFDF45405FB68398B5BD1D40F04BBD27CEDF45400BAC5DBBEFBC1D402D404B5B69E045400103000000"
    "010000000500000049002E0738BB1D40E099272D6EE045403443229BC6BC1D407D9D8766C3DF4540739F98EE97BC1D403D4985CCC1DF4540"
    "FC484C4076BB1D40152AA8053EE0454049002E0738BB1D40E099272D6EE04540010300000001000000050000009F9951C523BC1D4012FB99"
    "5DA7E04540D6D4E4A14CC01D407BF2F99EF4DF4540D5EC5B6327C01D402067B4FDEEDF45406A1FF5B896BC1D40A8F759A886E045409F9951"
    "C523BC1D4012FB995DA7E04540010300000001000000050000000F5F44C78FBB1D4068AB85FBCFE04540AF80B5F8A5C01D4023B54AFEFFDF"
    "4540F956E49074C01D40CF41C8A1FADF454000A6251FC8BB1D4063E19E67C1E045400F5F44C78FBB1D4068AB85FBCFE04540010300000001"
    "000000050000003A9AFB0B35BA1D40E1EF7A810BE14540A8A4A8912ABD1D407A0FECA7C6DF4540D3BBEF24FFBC1D405E79CD2DC5DF4540A3"
    "3752C5B5BA1D40B5BAAD9ABFE045403A9AFB0B35BA1D40E1EF7A810BE1454001030000000100000005000000C9686DE417BA1D40C24379A2"
    "31E145409E064B3493BA1D400AAE844B11E145405FF7752F8BBD1D408E8B0364CBDF45407A04FD2261BD1D4076FBCA40C9DF4540C9686DE4"
    "17BA1D40C24379A231E14540")
MONACO_SEA = (
    "010600000002000000010300000001000000230000007156A11459B31D40AE5B2D4988D945401F78D0C995AD1D404377605850D945405321"
    "1E8997A71D40F294D5743DD9454087CA6B4899A11D404377605850D9454035EC9AFDD59B1D40AE5B2D4988D945403E55701144971D4040EE"
    "F273D6D9454051E38AAEC89C1D40CD4593E3A0D945401D3A3DEFC6A21D407C6308008ED94540E990EF2FC5A81D40CD4593E3A0D945403B6F"
    "C07A88AE1D40382A60D4D8D945404400DB1DD8B31D4017F117AC33DA4540F9F0149C5DB71D40BE73DA2690DA4540613939D97FB81D403854"
    "06EDADDA45406652ACE051BC1D405B1B72E442DB454058982DCF68BC1D40CF42504148DB45403D83EFC3DBBC1D4073B1B1C359DB454034BA"
    "AD81B2BF1D40940315B803DC45408ADD140872C11D405F1F6F21BCDC454013F06B2409C21D40386A85E97BDD45408ADD140872C11D4011B5"
    "9BB13BDE454034BAAD81B2BF1D40DCD0F51AF4DE45402FC16C8909BD1D4044F61C5B93DF4540C0822149E1BD1D40FC82A2A699DF45401904"
    "531A58BE1D40AD33ED73A3DF45409C398D7A22C11D405BBEE6A436DF454093704B38F9C31D403A6C83B08CDE4540E993B2BEB8C51D406F50"
    "2947D4DD454072A609DB4FC61D409605137F14DD4540E993B2BEB8C51D40BDBAFCB654DC454093704B38F9C31D40F29EA24D9CDB45409C39"
    "8D7A22C11D40D14C3F59F2DA454097201A7350BD1D40AE85D3615DDA454098E103AF0FBA1D40EF65F5F307DA45407AE7BBB7A8B81D408D22"
    "E520E3D945407156A11459B31D40AE5B2D4988D9454001030000000100000004000000A9F5249E44BB1D400D71A60FEBDF4540F1438E3223"
    "BB1D40AC745796E7DF4540006DC2925BBB1D4070537E72EDDF4540A9F5249E44BB1D400D71A60FEBDF4540")


def test_the_coast_by_a_border_hands_out_only_sea_where_geos_overlay_slips():
    # GEOS's plain intersection of these returned 27,000 m² of Monaco's land outside the sea: France was drawn over
    # Monaco (a lighter triangle); snap-rounded it stays inside
    cells, sea = shapely.from_wkb(MONACO_CELLS), shapely.from_wkb(MONACO_SEA)
    assert world._share(cells, sea).difference(sea).area < 1e-10


def test_openstreetmaps_countries_tile_the_land_once(tmp_path):
    # Overture's OpenStreetMap countries: a country's rows are one shape; two drawn over each other (the Southern
    # Patagonian Ice Field in Chile's and Argentina's, the Moselle in Luxembourg's and Germany's) are shared out —
    # world.precise wants outlines that tile the land, Natural Earth's units then decide who holds it
    from shapely.geometry import box
    world.save_precise(tmp_path / "c.sqlite", {"AR": box(0, 0, 10, 10), "CL": box(9, 0, 12, 10).union(box(20, 0, 21, 1))})
    got = world.osm_countries(tmp_path / "c.sqlite")
    assert set(got) == {"AR", "CL"} and got["AR"].intersection(got["CL"]).area == 0
    assert got["CL"].equals(shapely.union_all([box(9, 0, 12, 10), box(20, 0, 21, 1)])) and got["AR"].equals(box(0, 0, 9, 10))


def test_the_fills_survive_a_shape_geos_cannot_cut():
    # a self-crossing outline (a bow tie) makes GEOS's difference throw "side location conflict" (the OSM build: Bir
    # Tawil) — the fill is cut from it made valid
    from shapely.geometry import Polygon, mapping
    bow = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
    fills = {"features": [{"properties": {"iso": "AAA"}, "geometry": mapping(box(-1, -1, 3, 3))}]}
    out = world.precise_fill({"BBB": bow}, fills, lines=[])
    assert out["AAA"].area == pytest.approx(16 - shapely.make_valid(bow).area)


def test_an_island_the_precise_source_leaves_out_keeps_natural_earths_shape():
    # OpenStreetMap's France has no Clipperton: a piece of a country of ours that touches none of the source's land
    # is kept as Natural Earth draws it (a whole country the source lacks already was)
    import shapely as sh
    units = {"FRA": sh.MultiPolygon([box(0, 0, 1, 1), box(10, 10, 10.1, 10.1)])}
    out = world.precise(units, {"FR": box(0, 0, 1.001, 1)})
    assert out["FRA"].intersects(box(10, 10, 10.1, 10.1)) and out["FRA"].area == pytest.approx(1.001 + 0.01)


def test_a_fill_geos_cannot_cut_is_cut_made_valid():
    from shapely.geometry import Polygon, mapping
    bow = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])                   # the fill itself crosses itself
    fills = {"features": [{"properties": {"iso": "AAA"}, "geometry": mapping(bow)}]}
    out = world.precise_fill({"BBB": box(1, -1, 3, 3)}, fills, lines=[])
    assert out["AAA"].area == pytest.approx(1.0)


def test_land_the_precise_source_leaves_out_comes_from_the_coarser_one_never_a_sliver_of_it():
    # Overture's OpenStreetMap countries lack French Guiana, Hong Kong, Åland (other rows there): CGAZ's ground no
    # OSM country covers is added when thicker than 2 × THIN; a strip along a border where the two disagree is not
    import shapely as sh
    osm = {"BR": box(0, 0, 10, 10)}
    cg = {"BRA": box(0, 0, 10.02, 10), "FRA": box(10.02, 0, 13, 3)}          # CGAZ's Brazil 0.02° past OSM's line
    got = world.fill_gaps(osm, cg)
    assert set(got) == {"BR", "FRA*"} and got["BR"].equals(box(0, 0, 10, 10))
    assert got["FRA*"].equals(box(10.02, 0, 13, 3)) and not got["FRA*"].intersects(sh.box(10, 0, 10.019, 10))


def test_a_union_geos_refuses_is_made_of_the_parts_made_valid():
    # the OSM build's coast step: "unable to assign free hole to a shell" by Peru's coast — the union is redone on the
    # parts made valid and snap-rounded
    from shapely.geometry import Polygon
    bow = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
    assert world.union_all([bow, box(1, -1, 3, 3)]).area == pytest.approx(9.0)
    assert world.union_all([box(0, 0, 1, 1), box(1, 0, 2, 1)]).area == pytest.approx(2.0)


def test_an_overlay_geos_refuses_is_redone_on_valid_snapped_parts():
    from shapely.geometry import Polygon
    bow = Polygon([(0, 0), (2, 2), (2, 0), (0, 2)])
    assert world.safe(shapely.difference, box(-1, -1, 3, 3), bow).area == pytest.approx(14.0)


def test_where_the_fills_hold_no_sea_by_a_border_no_ground_changes_hands_even_if_geos_overlay_slips(monkeypatch):
    # Kyé-Ossi on OpenStreetMap's borders: GEOS's plain difference of the fills by the precise ground (both valid)
    # returned the whole circle as "sea", and the nearest-coast cells handed it out — a round patch at the tripoint.
    # A plain difference that slips the same way here must change nothing: the sea is cut snap-rounded
    from shapely.geometry import Polygon
    aaa = Polygon([(-0.05, 0), (0.01, 0), (-0.03, 0.04), (-0.05, 0.04)])          # the border runs off the coast at 45°
    bbb = Polygon([(0.01, 0), (0.05, 0), (0.05, 0.04), (-0.03, 0.04)])
    fills = {"features": [{"properties": {"iso": k}, "geometry": g.__geo_interface__} for k, g in (("AAA", aaa), ("BBB", bbb))]}
    plain = shapely.difference
    monkeypatch.setattr(shapely, "difference", lambda a, b, **kw: plain(a, b, **kw) if kw else a)
    out = world.precise_fill({"AAA": aaa, "BBB": bbb}, fills)
    assert not out["AAA"].contains(Point(0.0, 0.015))                               # B's ground, nearest A's coast
    for k, g in (("AAA", aaa), ("BBB", bbb)):
        assert out[k].symmetric_difference(g).area < 1e-12


def test_a_fill_touching_the_circle_by_a_border_at_one_point_is_no_overlay_input():
    # the snap-rounded sea cut refuses mixed input ("Overlay input is mixed-dimension"): an islet's fill meeting the
    # circle round a border's end at a single point gave a point beside the polygons
    aaa, bbb = box(0, 0, 0.01, 0.01), box(0.01, 0, 0.05, 0.01)
    islet = box(0.0, -0.035, 0.02, -0.03)                                       # the circle's lowest point on its top edge
    fills = {"features": [{"properties": {"iso": "AAA"}, "geometry": box(-0.01, -0.01, 0.025, 0.01).__geo_interface__},
                          {"properties": {"iso": "BBB"}, "geometry": box(0.025, -0.01, 0.06, 0.01).__geo_interface__},
                          {"properties": {"iso": "ZZZ"}, "geometry": islet.__geo_interface__}]}
    out = world.precise_fill({"AAA": aaa, "BBB": bbb}, fills)
    assert out["ZZZ"].equals(islet) and out["BBB"].contains(Point(0.02, -0.001))


def test_a_natural_earth_islet_the_precise_source_covers_is_not_added_again_as_its_own():
    # an islet of Natural Earth's lying in a nook of the source's coast that the 0.01° rough outline smooths away was
    # taken for one the source lacks (Clipperton) and added whole: Nicaragua over Costa Rica at the San Juan's mouth,
    # France over Monaco
    from shapely.geometry import Polygon
    g = box(0, 0, 1, 1).union(Polygon([(1, 0.5), (1.005, 0.5), (1, 0.505)]))    # a nook the rough outline drops
    islet = box(1.001, 0.5005, 1.002, 0.5015)
    res = world.precise({"YYY": box(0, 0, 1, 1), "XXX": box(2, 0, 3, 1).union(islet)}, {"G": g, "H": box(2, 0, 3, 1)})
    assert res["XXX"].intersection(res["YYY"]).area == 0 and res["YYY"].contains(islet.centroid)


def test_a_tiny_country_inside_the_source_keeps_its_ground_though_the_rough_outline_misses_it():
    # the Vatican: OpenStreetMap's (0.008° across) smoothed at 0.01° shrank off Natural Earth's tiny box beside its edge,
    # so it had no owner, Italy took its ground and the Vatican was dropped from the map
    va = shapely.buffer(Point(0.5, 0.5), 0.004, quad_segs=16)
    it = box(0, 0, 1, 1).difference(va)
    vat = box(0.5031, 0.4995, 0.5036, 0.5005)                                   # inside the source's, by its edge
    assert not shapely.simplify(va, 0.01).intersects(vat)
    res = world.precise({"ITA": box(0, 0, 1, 1), "VAT": vat}, {"IT": it, "VA": va})
    assert res["VAT"].symmetric_difference(va).area < 1e-12 and res["ITA"].intersection(va).area < 1e-12


def test_beyond_the_precise_line_natural_earth_keeps_only_ground_a_dispute_says_it_holds_and_only_its_thick_part():
    # de facto borders: where the precise source draws a country of ours, Natural Earth's other unit takes ground there
    # only inside a dispute area it holds (Crimea: Russia), and only the thick part (the Danube: a 3 km strip with a few
    # 6 km spots is no call); outside any dispute the precise line is the de facto one (Libya–Chad, 9 km off the treaty
    # line Chad holds to; China's treaty gains from Tajikistan)
    strip, bulge = box(0, 1, 3, 1.02), box(1, 1, 1.1, 1.1)                       # 0.02° along the line, 0.1° square
    units = {"AAA": box(0, 1, 3, 2).difference(strip).difference(bulge), "BBB": box(0, 0, 3, 1).union(strip).union(bulge)}
    groups = {"A": box(0, 1, 3, 2), "B": box(0, 0, 3, 1)}
    res = world.precise(units, groups)
    assert res["AAA"].contains(Point(1.05, 1.08)) and res["AAA"].contains(Point(2.5, 1.01))   # no dispute: the precise line
    held = world.precise(units, groups, held=[("BBB", box(0.9, 0.9, 1.2, 1.2)), ("AAA", box(0, 0, 0.5, 0.5))])
    assert held["BBB"].contains(Point(1.05, 1.08))                                # held by it: its call
    assert held["AAA"].contains(Point(1.15, 1.01)) and not held["BBB"].contains(Point(2.5, 1.01))   # the thin rest: the line
    assert not held["AAA"].contains(Point(0.2, 0.2))                              # a holder Natural Earth does not draw there: nothing
    for r in (res, held):
        assert r["AAA"].intersection(r["BBB"]).area < 1e-12 and abs(r["AAA"].area + r["BBB"].area - 6) < 1e-9


def test_a_de_facto_call_the_precise_source_draws_by_law_keeps_natural_earths_holder():
    # Kafia Kingi: Sudan holds it, OpenStreetMap draws South Sudan's legal line — no Natural Earth dispute says so, a
    # point of the hand-kept list does; a piece without one follows the precise line
    a, b = box(1, 0.8, 1.2, 1), box(2, 0.8, 2.2, 1)
    units = {"AAA": box(0, 1, 3, 2).union(a).union(b), "BBB": box(0, 0, 3, 1).difference(a).difference(b)}
    res = world.precise(units, {"A": box(0, 1, 3, 2), "B": box(0, 0, 3, 1)}, de_facto={"AAA": [(1.1, 0.9)]})
    assert res["AAA"].contains(Point(1.1, 0.9)) and res["BBB"].contains(Point(2.1, 0.9))
    assert len(world.DE_FACTO["SDN"]) == 3        # Kafia Kingi, Heglig, the Wadi Halfa salient


def test_natural_earths_disputes_say_who_holds_each():
    from shapely.geometry import mapping
    gj = {"features": [{"properties": {"BRK_NAME": "Crimea", "NOTE_BRK": "Admin. by Russia; Claimed by Ukraine"}, "geometry": mapping(box(0, 0, 1, 1))},
                       {"properties": {"BRK_NAME": "Somaliland", "NOTE_BRK": "Self admin.; Claimed by Somalia"}, "geometry": mapping(box(2, 0, 3, 1))},
                       {"properties": {"NAME": "Bir Tawil", "NOTE_BRK": "Between Egypt and Sudan"}, "geometry": mapping(box(4, 0, 5, 1))},
                       {"properties": {"BRK_NAME": "Empty", "NOTE_BRK": "Admin. by Russia"}, "geometry": None}]}
    assert [(h, g.bounds) for h, g in world.held_areas(gj)] == [("RUS", (0, 0, 1, 1)), ("SOL", (2, 0, 3, 1))]   # nobody's: none
