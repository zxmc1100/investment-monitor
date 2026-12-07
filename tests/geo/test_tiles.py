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
    out = world.precise(units, groups)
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
