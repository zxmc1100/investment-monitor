"""De facto zones drawn from town marks: the legend and the marks read as the modules write them, the grid traced
into rings, and a holder's zone where its towns are."""
import json

import numpy as np

from monitor.geo import control, world

MODULE = '''return {
  marks = {
    { lat = "15.38", long = "44.21", mark = "Dot green 0d0.svg", marksize = "32", label = "[[Sanaa#x|Sanaa]]" },
    { lat = "15.2", long = "44.0", mark = "Abm-lime-icon.png", label = "[[Base]]" },
    { lat = "12.8", long = "45.0", mark = "Location dot red.svg", label = "[[Aden]]" },
    { lat = "14.5", long = "49.1", mark = "Location dot red.svg", label = "[[Mukalla]]" },
    { lat = "13.6", long = "44.0", mark = "80x80-red-lime-anim.gif", label = "[[Taiz]]" },
    { lat = "16.0", long = "48.0", mark = "Mountain pass 12x12 n.svg", label = "[[Pass]]" },
  },
  containerArgs = { 'Yemen',
    caption = [=[Control: [[File:Location dot red.svg|11px]] Under control of the [[Government]] ; [[File:Dot green 0d0.svg|11px]] [[Ansarullah (Houthis)]] and allies ; [[File:80x80-red-lime-anim.gif|11px]] 11px ; [[File:Abm-red-icon.png|15px]] Army base]=],
  },
}'''


def test_mark_files_read_as_their_colour():
    assert control.stem("Dot_green_ff4.svg") == "dot green ff4"
    assert [control.colour(f) for f in ("Dot green 0d0.svg", "Abm-lime-icon.png", "Location dot dark red.svg",
                                        "Map-dot-grey-68a.svg", "Gota01.svg")] == ["lime", "lime", "darkred", "grey", None]


def test_legend_names_holders_and_the_shared_mark_from_its_colours():
    leg = control.legend(MODULE)
    assert leg == {"location dot red": "Government", "dot green 0d0": "Ansarullah (Houthis) and allies",
                   "80x80-red-lime-anim": "CONTESTED: Government / Ansarullah"}       # the army base is no holder


def test_marks_go_to_their_holder_and_odd_files_are_counted():
    leg = control.legend(MODULE)
    pts, unmatched = control.marks(MODULE, leg)
    assert [(p[2], p[3]) for p in pts] == [("dot green 0d0", "Sanaa"), ("dot green 0d0", "Base"), ("location dot red", "Aden"),
                                           ("location dot red", "Mukalla"), ("80x80-red-lime-anim", "Taiz")]
    assert unmatched == {"mountain pass 12x12 n": 1}


def test_trace_outer_counter_clockwise_hole_clockwise():
    ring = control.trace(np.ones((2, 2), bool))
    assert len(ring) == 1 and ring[0][0] == ring[0][-1] and control._area(ring[0]) == 4
    donut = np.ones((3, 3), bool)
    donut[1, 1] = False
    areas = sorted(control._area(r) for r in control.trace(donut))
    assert areas == [-1, 9]
    pinch = np.array([[1, 0], [0, 1]], bool)                     # touching corners: two separate squares
    assert sorted(control._area(r) for r in control.trace(pinch)) == [1, 1]


def test_a_holders_zone_lies_where_its_towns_are():
    mod = control.parse(json.dumps({"Yemeni Civil War detailed map": {"text": MODULE, "rev": "2026-11-25T08:44:37Z"}}).encode())
    z = control.zones("Yemeni Civil War detailed map", mod["Yemeni Civil War detailed map"])
    held = {f["properties"]["name"]: f for f in z}
    assert set(held) == {"Ansarullah (Houthis) and allies", "CONTESTED: Government / Ansarullah"}    # the state: no zone
    h = held["Ansarullah (Houthis) and allies"]
    assert h["properties"]["towns"] == 2 and h["properties"]["rev"] == "2026-11-25" and h["properties"]["claimants"] == ["YEM"]
    rings = [poly[0] for poly in h["geometry"]["coordinates"]]
    assert any(control._inside(np.array([44.21]), np.array([15.38]), [r])[0] for r in rings)       # Sanaa inside
    assert not any(control._inside(np.array([45.0]), np.array([12.8]), [r])[0] for r in rings)     # Aden not
    assert all(r[0] == r[-1] for r in rings)


def test_every_country_a_module_is_read_for_is_on_the_map():
    assert {iso for m in control.MODULES.values() for iso in m} <= set(world.countries())
