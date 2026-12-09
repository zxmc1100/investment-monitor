"""GEO's pixel grid for a text client: countries and zones onto pixels, boxed to a country's largest piece."""
import json
import math

import pytest

from monitor.geo import raster
from tests.server.test_app import env, web  # noqa: F401  (fixtures)


def _box(x0, y0, x1, y1):
    return [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]


def _fc(feats):
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": props, "geometry": geom} for props, geom in feats]}


@pytest.fixture
def files(tmp_path):
    world = tmp_path / "world.json"
    world.write_text(json.dumps(_fc([
        ({"iso": "AAA", "mc": 3}, {"type": "MultiPolygon", "coordinates": [_box(0, 0, 10, 10), _box(100, 50, 101, 51)]}),
        ({"iso": "BBB", "mc": 1}, {"type": "Polygon", "coordinates": _box(20, 0, 30, 10)}),
        ({"iso": "TNY", "mc": 2}, {"type": "Polygon", "coordinates": _box(60, 0, 60.1, 0.1)}),
    ])), encoding="utf-8")
    areas = tmp_path / "areas.geojson"
    areas.write_text(json.dumps(_fc([
        ({"kind": "held", "hmc": 5, "state": "AAA", "name": "x", "claimants": ["BBB"]}, {"type": "Polygon", "coordinates": _box(2, 2, 4, 4)}),
        ({"kind": "presence", "fc": 7, "name": "g", "org": "Grp", "backer": "BBB"}, {"type": "Polygon", "coordinates": _box(6, 6, 8, 8)}),
        ({"kind": "front"}, {"type": "LineString", "coordinates": [[0, 5], [10, 5]]}),
    ])), encoding="utf-8")
    return world, areas, tmp_path / "missing.geojson"


def at(g, rows, lon, lat):
    """The index the grid holds at (lon, lat)."""
    lon0, lat0, lon1, lat1 = g["box"]
    i = int((lon - lon0) / (lon1 - lon0) * g["w"])
    j = int((lat1 - lat) / (lat1 - lat0) * g["h"])
    x = 0
    for idx, run in g[rows][j]:
        if i < x + run:
            return idx
        x += run
    raise AssertionError("pixel past the row")


def iso_at(g, lon, lat):
    i = at(g, "c", lon, lat)
    return None if i < 0 else g["isos"][i]


def test_a_country_fills_its_pixels_and_the_sea_is_minus_one(files):
    world, _, missing = files
    g = raster.grid(120, 40, world_file=world, areas_file=missing)
    assert set(g["isos"]) == {"AAA", "BBB", "TNY"} and g["mc"] == {"AAA": 3, "BBB": 1, "TNY": 2}
    assert len(g["c"]) == 40 and all(sum(r for _, r in row) == 120 for row in g["c"])
    assert iso_at(g, 5, 5) == "AAA" and iso_at(g, 25, 5) == "BBB"
    assert at(g, "c", 15, 5) == -1 and at(g, "c", -100, -40) == -1
    assert g["zones"] == [] and all(row == [[-1, 120]] for row in g["z"])     # no areas file: no zones, no error


def test_fit_boxes_the_largest_piece_padded_and_widened_to_the_aspect(files):
    world, areas, _ = files
    g = raster.grid(40, 20, fit="AAA", world_file=world, areas_file=areas)
    lon0, lat0, lon1, lat1 = g["box"]
    assert lon0 < 0 and lon1 > 10 and lat0 < 0 and lat1 > 10                  # padded round the piece
    assert lon1 < 60 and lat1 < 40                                            # the far islet does not stretch it
    assert abs((lon0 + lon1) / 2 - 5) < 1e-6 and abs((lat0 + lat1) / 2 - 5) < 1e-6
    aspect = (lon1 - lon0) * math.cos(math.radians((lat0 + lat1) / 2)) / (lat1 - lat0)
    assert abs(aspect - 40 / 20) < 0.01
    assert iso_at(g, 5, 9) == "AAA"


def test_a_small_country_gets_at_least_min_span(files):
    world, areas, _ = files
    lon0, lat0, lon1, lat1 = raster.grid(20, 20, fit="TNY", world_file=world, areas_file=areas)["box"]
    assert (lon1 - lon0) * math.cos(math.radians((lat0 + lat1) / 2)) >= raster.MIN_SPAN - 1e-9
    assert lat1 - lat0 >= raster.MIN_SPAN - 1e-9


def test_an_unknown_fit_or_none_is_the_world(files):
    world, areas, _ = files
    a = raster.grid(80, 40, fit="ZZZ", world_file=world, areas_file=areas)["box"]
    b = raster.grid(80, 40, world_file=world, areas_file=areas)["box"]
    assert a == b
    assert a[0] <= -180 and a[2] >= 180 and a[1] <= raster.WORLD_BOX[1] and a[3] >= raster.WORLD_BOX[3]


def test_zones_paint_over_countries_and_fronts_are_left_out(files):
    world, areas, _ = files
    g = raster.grid(200, 100, fit="AAA", world_file=world, areas_file=areas)
    z = g["zones"][at(g, "z", 3, 3)]
    assert z == {"kind": "held", "hmc": 5, "fc": None, "state": "AAA", "claimants": ["BBB"], "g": "x", "backer": None,
                 "label": "x"}
    assert iso_at(g, 3, 3) == "AAA"                               # the country under it is still known
    assert g["zones"][at(g, "z", 7, 7)] == {"kind": "presence", "hmc": None, "fc": 7, "state": None, "claimants": [],
                                            "g": "Grp", "backer": "BBB", "label": "g"}   # label: its name on the map      # g: org, else holder, else name (map.js GKEY)
    assert at(g, "z", 5, 5) == -1 and all(z["kind"] != "front" for z in g["zones"])


def test_the_route_answers_and_refuses_oversized_grids(env, files, monkeypatch):  # noqa: F811
    c, _, _ = env
    world, areas, _ = files
    monkeypatch.setattr(raster, "WORLD_FILE", world)
    monkeypatch.setattr(raster, "AREAS_FILE", areas)
    r = c.get("/api/geo/raster?w=40&h=20&fit=AAA")
    assert r.status_code == 200 and r.json()["w"] == 40 and set(r.json()["isos"]) == {"AAA", "BBB", "TNY"}
    assert c.get("/api/geo/raster?w=401&h=20").status_code in (400, 422)
    assert c.get("/api/geo/raster?w=40&h=0").status_code in (400, 422)
    assert c.get("/api/geo/areas").status_code == 200                       # the {name} route still answers


def test_a_box_past_180_wraps_round_to_the_other_side(tmp_path):
    w = tmp_path / "w.json"
    w.write_text(json.dumps(_fc([({"iso": "EAS", "mc": 1}, {"type": "Polygon", "coordinates": _box(150, 60, 180, 65)}),
                                 ({"iso": "WES", "mc": 2}, {"type": "Polygon", "coordinates": _box(-180, 60, -170, 65)})])),
                 encoding="utf-8")
    g = raster.grid(80, 20, fit="EAS", world_file=w, areas_file=tmp_path / "none")
    assert g["box"][2] > 185
    assert iso_at(g, 185, 62) == "WES"                            # 185° E is 175° W


def test_requests_paint_one_at_a_time(files, monkeypatch):
    """GEOS readies a prepared shape on its first use without a lock: two requests painting fresh shapes at once crashed
    the process (seen: SIGSEGV with 8 threads) — painting runs one request at a time."""
    import threading
    import time
    world, areas, _ = files
    raster.grid(10, 10, world_file=world, areas_file=areas)
    seen, lk, real = {"now": 0, "most": 0}, threading.Lock(), raster.shapely.contains_xy

    def slow(*a):
        with lk:
            seen["now"] += 1
            seen["most"] = max(seen["most"], seen["now"])
        time.sleep(0.01)
        with lk:
            seen["now"] -= 1
        return real(*a)

    monkeypatch.setattr(raster.shapely, "contains_xy", slow)
    ts = [threading.Thread(target=raster.grid, args=(40, 20), kwargs={"fit": f, "world_file": world, "areas_file": areas})
          for f in (None, "AAA", "BBB", "TNY")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert seen["most"] == 1


def test_a_wide_box_draws_the_world_once(files):
    world, areas, _ = files
    g = raster.grid(400, 20, world_file=world, areas_file=areas)
    assert g["box"][2] > 365
    assert iso_at(g, 5, 5) == "AAA" and iso_at(g, 365, 5) is None          # 365° = 5° again: sea, not a second AAA
