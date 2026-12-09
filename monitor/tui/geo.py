"""GEO's map colours, as web/app/render/map.js paints them: its palettes, `viewPaint` (a data view's colour per country,
checked against map.js through node) and a pixel's colour — the country under it, on CONTROL the zone over it. Reduced
from the browser's focus: the cursor's country in its accent, ground it holds lighter; no allies' tints, hatching or
lines. Pure, stdlib."""

from __future__ import annotations

import math
import re

from monitor.tui.fmt import _fixed
from monitor.tui.term import blend

MC = ["#2a2d33", "#34303c", "#2c3530", "#38322d", "#2c323b", "#372e35", "#30362c", "#2b3437", "#36352b", "#322e3a"]
WORLD_MC = ["#3f4a55", "#33503f", "#733a35", "#304a6d", "#7a5a30", "#57706a", "#5a4080", "#7d6b3c", "#783a4e", "#2f6a5a"]
FACTION = ["#6f8f3a", "#b8953a", "#6f9fbf", "#8e3a3a", "#7a5a9a", "#3f8a7a", "#b0703a", "#9a9a52", "#4f6faf", "#a05a7a"]
ACCENT = ["#c0392b", "#2e7d4f", "#c99a2e", "#2f6fb3", "#8a55b3", "#d0703a", "#2f8f8f", "#b03a78", "#7d8f2f", "#5566c0"]
CAMP = {"WESTERN": "#2f6fb3", "EASTERN": "#b3402f", "BOTH": "#8a55b3", "NONE": "#3a3f47"}
NODATA = "#23272e"
SEA = "#06080b"
BUFFER = "#c8ccd2"
HUES = {"red": (255, 61, 61), "amber": (255, 176, 0), "green": (0, 230, 118), "violet": (190, 120, 255),
        "cyan": (0, 200, 255), "blue": (90, 150, 255), "pink": (255, 90, 170)}
METRIC = {"WAR": "deaths", "TENSION": "gpr", "SANCTIONS": "regimes", "TARIFFS": "tar", "EXPOSURE": "held", "MINERALS": "min",
          "ENERGY": "en"}
HUE = {"WAR": "red", "TENSION": "amber", "SANCTIONS": "violet", "TARIFFS": "pink", "EXPOSURE": "green", "MINERALS": "cyan",
       "ENERGY": "amber"}


def _round(x: float) -> int:
    """Math.round: halves up."""
    return math.floor(x + 0.5)


def _num(v: float) -> str:
    """A number as JS writes it in a template string."""
    if float(v).is_integer() and abs(v) < 1e21:
        return str(int(v))
    return re.sub(r"e([+-])0*(\d)", r"e\1\2", repr(float(v)))


def ramp(t: float, hue: str) -> str:
    """map.js ramp: value → colour on a dark → hot ramp, t in [0, 1]."""
    k, base = max(0.0, min(1.0, t)), (35, 39, 46)
    return "rgb(" + ",".join(str(_round(b + (h - b) * (0.15 + 0.85 * k))) for b, h in zip(base, HUES[hue])) + ")"


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def view_paint(view: str, nodes: dict) -> dict:
    """map.js viewPaint(view, nodes): {fill: {iso: colour} | None, legend: [[label, colour]]}. TRADE / TRADE WAR read
    served files this client does not fetch: no fill (political colours)."""
    items = list((nodes or {}).items())
    if view == "BLOCS":
        return {"fill": {iso: CAMP.get(n.get("align"), CAMP["NONE"]) for iso, n in items}, "legend": [[k, c] for k, c in CAMP.items()]}
    metric = METRIC.get(view)
    if metric is None:
        return {"fill": None, "legend": []}
    hue = HUE[view]

    def val(n):
        if metric == "regimes":
            return len(n.get("regimes") or []) + len(n.get("us") or []) or None
        if metric == "min":
            return max(m[1] for m in n["min"]) if n.get("min") else None
        if metric in ("tar", "en"):
            v = n.get(metric)
            return v[0] if v else None
        return n.get(metric)

    vals = [v for v in (val(n) for _, n in items) if _is_num(v) and v > 0]
    hi = max([1e-9, *vals])

    def t(v):
        if metric == "deaths":
            return math.log10(1 + v) / math.log10(1 + hi)
        return v / 100 if metric in ("gpr", "min", "en") else v / hi

    fill = {}
    for iso, n in items:
        v = val(n)
        fill[iso] = ramp(t(v), hue) if _is_num(v) and v > 0 else NODATA
    label = {"WAR": ["FEW DEATHS", "MOST"], "TENSION": ["LOW IN OWN HISTORY", "HIGHEST"],
             "SANCTIONS": ["1 REGIME / PROGRAM", _num(hi)], "TARIFFS": ["1 US TARIFF HEADING", f"{_num(hi)} HEADINGS"],
             "EXPOSURE": ["SMALL", f"{_fixed(hi, 1)} %"], "MINERALS": ["SMALL SHARE", "100 % OF A MINERAL"],
             "ENERGY": ["LITTLE FOSSIL POWER", "ALL FOSSIL (COAL GAS OIL)"]}[view]
    return {"fill": fill, "legend": [[label[0], ramp(0.05, hue)], [label[1], ramp(1, hue)], ["NO DATA", NODATA]]}


def hexof(colour: str) -> str:
    """#rrggbb from #rrggbb or rgb(r,g,b)."""
    if colour.startswith("rgb("):
        return "#%02x%02x%02x" % tuple(int(x) for x in colour[4:-1].split(","))
    return colour


def mix(a: str, b: str, t: float) -> str:
    """map.js mix: a moved t of the way to b."""
    return "#" + "".join("%02x" % _round(int(a[i:i + 2], 16) * (1 - t) + int(b[i:i + 2], 16) * t) for i in (1, 3, 5))


def pixel(view: str, fill: dict | None, cur: str | None, mc: dict, iso: str | None, zone: dict | None) -> str:
    """One pixel's colour: sea; a data view's country colour; else the country's political colour (the cursor's in its
    accent, the others muted — the world's own colours when none is picked), and on CONTROL the zone over it."""
    if iso is None:
        return SEA
    if fill is not None:
        return hexof(fill.get(iso, NODATA))
    pal = MC if cur in mc else WORLD_MC
    accent = ACCENT[(mc.get(cur) or 0) % len(ACCENT)] if cur in mc else None
    country = accent if iso == cur and accent else pal[(mc.get(iso) or 0) % len(pal)]
    if view != "CONTROL" or not zone:
        return country
    kind = zone.get("kind")
    if kind == "buffer":
        return BUFFER
    if kind == "held" and accent and zone.get("state") == cur:
        return mix(accent, "#ffffff", 0.4)
    if zone.get("hmc") is not None:
        colour = pal[zone["hmc"] % len(pal)]
    elif zone.get("fc") is not None:
        colour = FACTION[zone["fc"] % len(FACTION)]
    else:
        return country
    return blend(colour, 0.5, country) if kind == "presence" else colour
