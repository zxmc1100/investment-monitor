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


def test_pixel_colours():
    mc = {"AAA": 3, "BBB": 1}
    fill = {"AAA": "rgb(10,20,30)"}
    assert G.pixel("WAR", fill, "AAA", mc, None, None) == G.SEA
    assert G.pixel("WAR", fill, "AAA", mc, "AAA", None) == "#0a141e"
    assert G.pixel("WAR", fill, "AAA", mc, "BBB", None) == G.NODATA
    held = {"kind": "held", "hmc": 5, "fc": None, "state": "AAA"}
    assert G.pixel("WAR", fill, "AAA", mc, None, held) == G.SEA                  # a zone at sea in a data view
    assert G.pixel("WAR", fill, "AAA", mc, "BBB", held) == G.NODATA              # data views paint no zones
    accent = G.ACCENT[3]
    assert G.pixel("CONTROL", None, "AAA", mc, "AAA", None) == accent
    assert G.pixel("CONTROL", None, "AAA", mc, "BBB", None) == G.MC[1]
    assert G.pixel("CONTROL", None, None, mc, "BBB", None) == G.WORLD_MC[1]      # no country picked: the world's colours
    assert G.pixel("CONTROL", None, "AAA", mc, "BBB", held) == G.mix(accent, "#ffffff", 0.4)   # ground the pick holds
    assert G.pixel("CONTROL", None, "BBB", mc, "AAA", held) == G.MC[5]          # held by another: its holder's colour
    group = {"kind": "self", "hmc": None, "fc": 7, "state": None}
    assert G.pixel("CONTROL", None, "AAA", mc, "BBB", group) == G.FACTION[7]
    assert G.pixel("CONTROL", None, "AAA", mc, "BBB", {**group, "kind": "buffer"}) == G.BUFFER
    active = {"kind": "presence", "hmc": None, "fc": 2, "state": None}
    assert G.pixel("CONTROL", None, "AAA", mc, "BBB", active) == blend(G.FACTION[2], 0.5, G.MC[1])
    assert G.pixel("SHIPPING", None, "AAA", mc, "BBB", group) == G.MC[1]         # zones only on CONTROL
    assert G.pixel("CONTROL", None, "AAA", mc, "ZZZ", None) == G.MC[0]          # a country without a colour index


def test_mix_and_hexof():
    assert G.mix("#000000", "#ffffff", 0.5) == "#808080"
    assert G.hexof("rgb(255,0,16)") == "#ff0010" and G.hexof("#abcdef") == "#abcdef"
