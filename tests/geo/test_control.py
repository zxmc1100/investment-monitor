"""De facto zones drawn from town marks: the legend and the marks read as the modules write them, a holder's zone
where its towns are, on the country's districts (whole where its towns agree, split by nearest town where not)."""
import json

from shapely.geometry import Point, box, mapping, shape

from monitor.geo import control, world

MODULE = '''return {
  marks = {
    { lat = "15.38", long = "44.21", mark = "Dot green 0d0.svg", marksize = "32", label = "[[Sanaa#x|Sanaa]]" },
    { lat = "15.2", long = "44.0", mark = "Abm-lime-icon.png", label = "[[Base]]" },
    { lat = "13.0", long = "45.0", mark = "Location dot red.svg", label = "[[Aden]]" },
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


def _yemen():
    return control.parse(json.dumps({"Yemeni Civil War detailed map": {"text": MODULE, "rev": "2026-11-25T08:44:37Z"}}).encode())[
        "Yemeni Civil War detailed map"]


def test_a_holders_zone_lies_where_its_towns_are():
    z = control.zones("Yemeni Civil War detailed map", _yemen())        # no districts: the country by nearest town
    held = {f["properties"]["name"]: f for f in z}
    assert set(held) == {"Ansarullah (Houthis) and allies", "CONTESTED: Government / Ansarullah"}    # the state: no zone
    h = held["Ansarullah (Houthis) and allies"]
    assert h["properties"]["towns"] == 2 and h["properties"]["rev"] == "2026-11-25" and h["properties"]["claimants"] == ["YEM"]
    g = shape(h["geometry"])
    assert g.contains(Point(44.21, 15.38)) and not g.contains(Point(45.0, 13.0)) and h["properties"]["edges"] is None


def test_a_district_goes_whole_when_its_towns_agree_and_is_split_when_they_do_not():
    districts = {"YEM": {"level": "ADM2", "year": "2021", "shapes": [mapping(box(42, 14.5, 46, 19)),     # Houthi towns only
                                                                     mapping(box(42, 11, 46, 14.5)),     # Aden + contested Taiz
                                                                     mapping(box(46, 11, 55, 19))]}}     # Mukalla: the state
    z = {f["properties"]["name"]: f for f in control.zones("Yemeni Civil War detailed map", _yemen(), districts)}
    houthi, taiz = shape(z["Ansarullah (Houthis) and allies"]["geometry"]), shape(z["CONTESTED: Government / Ansarullah"]["geometry"])
    assert houthi.contains(Point(44.5, 16.5)) and not houthi.contains(Point(44.2, 13.4))    # the whole district, no more
    assert taiz.contains(Point(44.2, 13.4)) and not taiz.contains(Point(44.8, 13.0))         # nearer Taiz | nearer Aden
    assert houthi.intersection(taiz).area == 0 and z["Ansarullah (Houthis) and allies"]["properties"]["edges"] == "ADM2 2021"
    assert all(control._shapes()["YEM"].buffer(1e-3).contains(shape(f["geometry"])) for f in z.values())   # never spills


def test_a_district_without_towns_follows_only_a_near_one(monkeypatch):
    monkeypatch.setattr(control, "_shapes", lambda: {"YEM": box(40, 10, 60, 20)})
    districts = {"YEM": {"level": "ADM2", "year": "2021", "shapes": [mapping(box(42, 14.5, 44, 15.5)),   # Sanaa
                                                                     mapping(box(44, 15.5, 44.5, 16)),   # empty, ~20 km off
                                                                     mapping(box(46, 19, 47, 20))]}}     # empty, ~400 km off
    z = {f["properties"]["name"]: f for f in control.zones("Yemeni Civil War detailed map", _yemen(), districts)}
    houthi = shape(z["Ansarullah (Houthis) and allies"]["geometry"])
    assert houthi.contains(Point(44.25, 15.8)) and not houthi.contains(Point(46.5, 19.5))


def test_every_country_a_module_is_read_for_is_on_the_map():
    assert {iso for m in control.MODULES.values() for iso in m} <= set(world.countries())


def test_a_country_drawn_in_several_features_is_all_of_them():
    s = control._shapes()["FRA"]                   # mainland France and Clipperton Island
    assert s.contains(Point(2.35, 48.85)) and s.bounds[0] < -100


def test_colombia_s_groups_are_active_in_the_municipalities_of_their_recent_cases():
    sq = lambda x, y: mapping(box(x, y, x + 0.5, y + 0.5))
    districts = {"COL": {"level": "ADM2", "year": 2020, "shapes": [sq(-74.5, 4), sq(-76, 2), sq(-73, 6)]}}
    cases = [[2026, 6, -74.2, 4.2, "ELN"], [2026, 5, -74.3, 4.3, "FARC dissidents"], [2026, 1, -74.4, 4.4, "ELN"],
             [2025, 8, -75.8, 2.2, "FARC dissidents"],
             [2024, 6, -72.8, 6.2, "Clan del Golfo"]]                 # older than 24 months back from 2026-06
    got = {f["properties"]["holder"]: f for f in control.presence({"cases": cases}, districts)}
    assert set(got) == {"ELN", "FARC dissidents"}                         # most cases in the first: ELN
    assert got["ELN"]["properties"]["kind"] == "presence" and got["ELN"]["properties"]["towns"] == 1
    assert got["ELN"]["properties"]["rev"] == "CASES 2024-07 TO 2026-06"
    assert shape(got["FARC dissidents"]["geometry"]).contains(Point(-75.8, 2.2))
    assert control.presence({"cases": cases}, {}) == []                   # no municipalities: nothing, not the country
