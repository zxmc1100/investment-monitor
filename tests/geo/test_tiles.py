"""The map's precise countries: shared out from a precise source, then cut into vector tiles."""
import shapely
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
