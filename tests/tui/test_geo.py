"""GEO's map colours in the TUI are the browser's: map.js's palettes, and a pixel's colour by the same rules."""
import json
import re
from pathlib import Path

from monitor.tui import geo as G
from monitor.tui.term import blend

MAP_JS = (Path(__file__).parents[2] / "web/app/render/map.js").read_text(encoding="utf-8")


def js_const(name):
    m = re.search(rf"^const {name} = (.+?);\s*(//.*)?$", MAP_JS, re.M)
    return m.group(1)


def test_palettes_are_map_js_own():
    for name in ("MC", "WORLD_MC", "FACTION", "ACCENT"):
        assert getattr(G, name) == json.loads(js_const(name)), name
    assert G.CAMP == json.loads(re.sub(r"(\w+):", r'"\1":', js_const("CAMP")))
    assert f'"{G.NODATA}"' == js_const("NODATA")
    assert re.search(rf'BUFFER = "{G.BUFFER}"', MAP_JS) and re.search(rf'SEA = "{G.SEA}"', MAP_JS)


def test_mix_and_hexof():
    assert G.mix("#000000", "#ffffff", 0.5) == "#808080"
    assert G.hexof("rgb(255,0,16)") == "#ff0010" and G.hexof("#abcdef") == "#abcdef"


# ── CONTROL around the cursor, as map.js paint() draws it ─────────────────────────────────────────
NODES = {"IRN": {"name": "Iran"}, "LBN": {"name": "Lebanon"}, "LBY": {"name": "Libya"}, "SDN": {"name": "Sudan"}}
P = {"nodes": NODES, "ties": [], "reach": {"inf": {"IRN": [["proxy", ["Hezbollah", "LBN"]]]}, "ties": []}}
MCS = {"IRN": 4, "LBN": 1, "LBY": 2, "SDN": 3}
HEZ = {"kind": "held", "hmc": None, "fc": 2, "state": None, "claimants": ["LBN"], "g": "Hezbollah", "backer": None}
LNA = {"kind": "held", "hmc": None, "fc": 0, "state": None, "claimants": ["LBY"], "g": "LNA", "backer": None}
MINE = {"kind": "held", "hmc": 4, "fc": None, "state": "IRN", "claimants": ["IRQ"], "g": "IRN", "backer": None}
ACT = {"kind": "presence", "hmc": None, "fc": 5, "state": None, "claimants": ["IRN"], "g": "Jaish", "backer": None}


def land(c):
    return blend(c, 0.92, G.SEA)


def test_control_paints_the_pick_its_reach_and_mutes_the_rest():
    zones = [HEZ, LNA, MINE, ACT]
    ctx = G.paint_ctx("CONTROL", P, "IRN", MCS, zones)
    f = ctx["f"]
    assert G.pixel(ctx, "IRN", None) == land(f["accent"])                        # the pick in its accent
    assert G.pixel(ctx, "LBN", None) == land(f["fill"]["LBN"]) != land(G.MC[1])   # what it reaches: a shade of it
    assert G.pixel(ctx, "LBY", None) == land(G.MC[2])                             # the rest muted
    assert G.pixel(ctx, "LBN", HEZ) == blend(f["zones"]["Hezbollah"], 0.82, land(f["fill"]["LBN"]))   # its proxy's ground
    assert G.pixel(ctx, "LBY", LNA) == blend(G.factions_beside(f["accent"])[0], 0.22, land(G.MC[2]))  # another's group faint
    assert G.pixel(ctx, "IRQ", MINE) == f["held"]                                 # its ground beyond its border
    assert G.pixel(ctx, "IRN", ACT) == blend(G.factions_beside(f["accent"])[5], 0.7, land(f["accent"]))   # active on it
    assert G.pixel(ctx, None, None) == G.SEA
    assert G.pixel(ctx, None, LNA) == blend(G.factions_beside(f["accent"])[0], 0.22, G.SEA)   # a zone's strip at sea


def test_no_pick_is_the_world_in_its_colours_and_data_views_paint_no_zones():
    ctx = G.paint_ctx("CONTROL", P, None, MCS, [LNA])
    assert ctx["f"] is None
    assert G.pixel(ctx, "LBY", None) == land(G.WORLD_MC[2])
    assert G.pixel(ctx, "LBY", LNA) == blend(G.FACTION[0], 0.82, land(G.WORLD_MC[2]))
    war = G.paint_ctx("WAR", {"nodes": {"LBY": {"deaths": 5}}}, "LBY", MCS, [LNA])
    assert G.pixel(war, "LBY", LNA) == land(G.hexof(G.view_paint("WAR", {"LBY": {"deaths": 5}})["fill"]["LBY"]))
    ship = G.paint_ctx("SHIPPING", P, "IRN", MCS, [LNA])
    assert G.pixel(ship, "IRN", LNA) == land(G.MC[4])                             # no accent, no zones (the browser's)


def test_the_legend_keeps_only_what_was_drawn():
    ctx = G.paint_ctx("CONTROL", P, "IRN", MCS, [HEZ, LNA])
    for iso, z in (("IRN", None), ("LBY", LNA), ("LBN", HEZ)):
        G.pixel(ctx, iso, z)
    labels = [r[0] for r in G.legend(ctx)]
    assert labels[0] == "IRAN" and "PROXY · 2" in labels and "Hezbollah" in labels    # a zone by its name: no labels on the picture
    assert "LNA" not in labels and "ARMED GROUP · SELF-RULED" not in labels           # another's group, faint: not named
    other = {"kind": "held", "hmc": 2, "fc": None, "state": "LBY", "claimants": ["SDN"], "g": "LBY", "backer": None, "label": "Kufra"}
    G.pixel(ctx, "SDN", other)
    assert "Kufra (LBY)" not in [r[0] for r in G.legend(ctx)]                       # another state's ground: its land colour, unnamed
    assert "ITS GROUND BEYOND ITS BORDER" not in labels and "BUFFER ZONE" not in labels
    war = G.paint_ctx("WAR", {"nodes": {"A": {"deaths": 5}, "B": {}}}, "A", {}, [])
    G.pixel(war, "A", None)
    assert [r[0] for r in G.legend(war)] == ["FEW DEATHS", "MOST"]                # a ramp's ends stay, NO DATA unseen
    G.pixel(war, "B", None)
    assert [r[0] for r in G.legend(war)][-1] == "NO DATA"


def test_the_legend_names_zones_in_the_colour_drawn_the_largest_first():
    big = {**HEZ, "g": "Big", "label": "Big Group", "claimants": ["IRN"]}
    act = {**ACT, "label": "Jaish"}
    egy = {"kind": "held", "hmc": 7, "fc": None, "state": "EGY", "claimants": ["IRN"], "g": "EGY", "backer": None, "label": "Halayib"}
    ctx = G.paint_ctx("CONTROL", P, "IRN", MCS, [big, act, egy])
    drawn = [G.pixel(ctx, "IRN", big) for _ in range(3)] + [G.pixel(ctx, "IRN", act), G.pixel(ctx, "IRN", egy), G.pixel(ctx, "IRN", egy)]
    rows = G.legend(ctx)
    named = [r for r in rows if r[0] in ("Big Group", "Halayib (EGY)", "Jaish · ACTIVE")]
    assert [r[0] for r in named] == ["Big Group", "Halayib (EGY)", "Jaish · ACTIVE"]                   # by pixels drawn
    assert [r[1] for r in named] == [drawn[0], drawn[4], drawn[3]]                                     # the colour on screen
    world = G.paint_ctx("CONTROL", P, None, MCS, [big, egy])
    G.pixel(world, "IRN", big)
    G.pixel(world, "IRN", egy)
    assert [r[0] for r in G.legend(world)] == ["Big Group"]       # the world view names its groups; a state's ground reads as its land
