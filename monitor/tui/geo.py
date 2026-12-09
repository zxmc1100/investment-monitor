"""GEO's map colours, as web/app/render/map.js paints them: its palettes, `viewPaint` (a data view's colour per country),
CONTROL's focus round the cursor (`focus`, `groupsOn`, `besideGroups`, `factionsBeside`, `withBacks` — checked against
map.js through node) and a pixel's colour (`paint_ctx` once a picture, `pixel` per pixel), with the legend of what was
drawn. Not drawn here: hatching, lines, labels, bases. Pure, stdlib."""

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


# ── CONTROL around the cursor: map.js focus, groupsOn, besideGroups, factionsBeside, withBacks, paint ──────────────
TIE = ["#8fa3ba", "#9a8fd6", "#7fa08a", "#c0a070", "#b08898", "#7fb0b8", "#a8a070"]
SHADE = [0.2, 0.6, 0.8]                  # a reach's kinds toward white, the first darkest
TIE_WORD = {"allied": "ALLIED", "reported": "REPORTED TIE", "alleged": "ALLEGED TIE", "backs": "IT BACKS"}
ON_WORD = {"partners": "PARTNER OF", "treaty ally": "TREATY ALLY OF", "backs": "BACKED BY"}
DATA_VIEWS = set(METRIC) | {"BLOCS"}
SEEN_OP = 0.5        # a zone drawn at least this strong is named in the legend (the picture has no labels); fainter: others'


def reach_word(k: str) -> str:
    return TIE_WORD.get(k, k.upper())


def gkey(q: dict) -> str:
    """map.js GKEY: a zone's group — org, else holder, else name (the server sends it as `g`)."""
    if "g" in q:
        return q["g"]
    return next((q[k] for k in ("org", "holder", "name") if q.get(k) is not None), "")


def by_kind(xs) -> list:
    out: dict = {}
    for k, t in xs:
        out.setdefault(k, []).append(t)
    return [[k, v] for k, v in out.items()]


def reach_of(reach, key) -> dict:
    """map.js reachOf: {out [[kind, targets]], on [[kind, state]], ties [[kind, other]]}."""
    inf = (reach or {}).get("inf") or {}
    on = [[k, st] for st, rows in inf.items() for k, t in rows if key in t]
    ties = [[k, b if a == key else a] for a, b, k in (reach or {}).get("ties") or [] if key in (a, b)]
    return {"out": inf.get(key) or [], "on": on, "ties": ties}


def focus(cur, nodes: dict, ties=(), mc=None, reach=None) -> dict | None:
    """map.js focus: the cursor's country in its accent, what it reaches in shades of it kind by kind, then its ties."""
    mc = mc or {}
    if cur not in (nodes or {}):
        return None
    accent = ACCENT[(mc.get(cur) or 0) % len(ACCENT)]
    fill, shown, zones, rfill, rows, label = {cur: accent}, [], {}, {}, [], {}
    r = reach_of(reach, cur)
    for i, (kind, targets) in enumerate([*r["out"], *by_kind(r["ties"])]):
        colour = mix(accent, "#ffffff", SHADE[min(i, len(SHADE) - 1)])
        for t in targets:
            if t in nodes:
                if t not in fill:
                    label[t] = reach_word(kind)
                fill[t] = rfill[t] = fill.get(t, colour)
                nm = nodes[t].get("name")
                if nm:
                    zones.setdefault(nm, fill[t])
                    if label.get(nm) is None and label.get(t) is not None:
                        label[nm] = label[t]
            else:
                zones.setdefault(t, colour)
                label.setdefault(t, reach_word(kind))
        rows.append([reach_word(kind), colour, len(targets)])

    def has(iso, t):
        return t in ((nodes.get(iso) or {}).get("blocs") or [])

    for t, name, owner in ties:
        members = ([iso for iso in nodes if has(iso, t)] if owner == cur
                   else ([owner] if owner else [iso for iso in nodes if iso != cur and has(iso, t)]) if has(cur, t) else [])
        fresh = [iso for iso in members if iso not in fill]
        if not fresh:
            continue
        colour = TIE[len(shown) % len(TIE)]
        for iso in fresh:
            fill[iso] = colour
            label[iso] = name if t == "MNNA" else t
        shown.append([t, name, colour, len(members)])
    for iso, d in nodes.items():
        sov = d.get("sov")
        if sov is not None and sov in fill and iso not in fill:     # Greenland as Denmark
            fill[iso] = fill[sov]
            if label.get(sov):
                label[iso] = label[sov]
    return {"accent": accent, "held": mix(accent, "#ffffff", 0.4), "fill": fill, "ties": shown, "zones": zones,
            "rfill": rfill, "reach": rows, "label": label}


def groups_on(zones: list, iso) -> list:
    """map.js groupsOn: the armed groups with ground on a country."""
    out = []
    for q in zones:
        g = gkey(q)
        if q.get("fc") is not None and (q.get("state") == iso or iso in (q.get("claimants") or [])) and g not in out:
            out.append(g)
    return out


def factions_beside(accent: str, near: float = 70) -> list:
    """map.js factionsBeside: a faction near the pick's own colour darkens."""
    a = [int(accent[i:i + 2], 16) for i in (1, 3, 5)]
    d = lambda c: math.hypot(*(int(c[i:i + 2], 16) - v for i, v in zip((1, 3, 5), a)))   # noqa: E731
    return [mix(c, "#06080b", 0.5) if d(c) < near else c for c in FACTION]


def beside_groups(f, cur, zones: list, mc=None, night: bool = False) -> dict:
    """map.js besideGroups: another's group on ground the pick tints — muted, opaque. (night: DARK only; not used here)"""
    if not f:
        return {}
    mc, own, out = mc or {}, set(groups_on(zones, cur)), {}
    for iso in [k for k in f["fill"] if k != cur]:
        for q in zones:
            g = gkey(q)
            if (q.get("fc") is None or g in out or g in own or g in f["zones"]
                    or not (q.get("state") == iso or iso in (q.get("claimants") or []))):
                continue
            out[g] = "#111316" if night else mix(MC[(mc.get(iso) or 0) % len(MC)], FACTION[q["fc"] % len(FACTION)], 0.22)
    return out


def with_backs(reach, nodes: dict, zones: list) -> dict:
    """map.js withBacks: each state's backed breakaways first in its reach (a node's `bk`, a zone's `backer`)."""
    add: dict = {}
    named = {n.get("name") for n in (nodes or {}).values()}

    def put(st, k):
        a = add.setdefault(st, [])
        if k not in a:
            a.append(k)

    for iso, n in (nodes or {}).items():
        if n.get("bk"):
            put(n["bk"], iso)
    for q in zones:
        k = gkey(q)
        if q.get("backer") and k not in named:
            put(q["backer"], k)
    if not add:
        return reach
    inf = dict((reach or {}).get("inf") or {})
    for st, ts in add.items():
        inf[st] = [["backs", ts], *(inf.get(st) or [])]
    return {**(reach or {}), "inf": inf}


def _pal(pal: list, i) -> str:
    """A MapLibre match on 0…n−1, the first colour otherwise."""
    return pal[i] if isinstance(i, int) and 0 <= i < len(pal) else pal[0]


def _zone_fill(q: dict, pal: list, fac: list) -> str:
    if q.get("kind") == "buffer":
        return BUFFER
    if q.get("hmc") is not None:
        return _pal(pal, q["hmc"])
    if q.get("fc") is not None:
        return _pal(fac, q["fc"])
    return "#000000"


def _zone_opacity(q: dict, focused: bool) -> float:
    """map.js ZONE_OPACITY."""
    if q.get("kind") == "buffer":
        return 0.55
    if q.get("hmc") is not None:
        return 1.0
    if q.get("kind") == "presence":
        return 0.7 if focused else 0.45
    return 0.82 if q.get("fc") is not None else 0.0


def paint_ctx(view: str, p: dict, cur, mc: dict, zones: list) -> dict:
    """What every pixel of one picture shares (map.js paint): the view's fill, on CONTROL the focus round the cursor."""
    nodes = p.get("nodes") or {}
    vp = view_paint(view, nodes)
    ctx = {"view": view, "fill": vp["fill"], "legend": vp["legend"], "mc": mc or {}, "cur": cur, "seen": set(), "f": None,
           "nodes": nodes, "named": {}}
    if view == "CONTROL":
        f = focus(cur, nodes, p.get("ties") or [], mc, with_backs(p.get("reach"), nodes, zones))
        ctx["f"] = f
        if f:
            ctx.update(groups=groups_on(zones, cur), beside=beside_groups(f, cur, zones, mc),
                       fac=factions_beside(f["accent"]))
    return ctx


def _land(ctx: dict, iso) -> str:
    mc, f = ctx["mc"], ctx["f"]
    if ctx["fill"] is not None:
        return hexof(ctx["fill"].get(iso, NODATA))
    if f:
        return f["fill"].get(iso) or _pal(MC, mc.get(iso) or 0)
    return _pal(WORLD_MC if ctx["view"] == "CONTROL" else MC, mc.get(iso) or 0)


def _zone(ctx: dict, q: dict) -> tuple:
    """(colour, opacity, named) of a zone on CONTROL (map.js paint: areas-fill); named: the legend says what it is — with a
    pick, only its own, what it reaches and another's group muted on its tints (another state's ground reads as its land)."""
    f, cur, g = ctx["f"], ctx["cur"], gkey(q)
    if not f:
        return _zone_fill(q, WORLD_MC, FACTION), _zone_opacity(q, False), q.get("hmc") is None
    named = {**ctx["beside"], **f["zones"]}
    if q.get("state") == cur and q.get("kind") == "held":
        colour = f["held"]
    else:
        colour = named.get(g) or _zone_fill(q, MC, ctx["fac"])
    mine = q.get("state") == cur or cur in (q.get("claimants") or []) or (q.get("fc") is not None and g in ctx["groups"])
    if mine or g in f["zones"]:
        return colour, _zone_opacity(q, True), True
    if q.get("fc") is not None and g in ctx["beside"]:
        return colour, 1.0, True
    if q.get("hmc") is not None:
        return colour, 1.0, False
    return colour, 0.22 if q.get("fc") is not None else 0.0, False


def pixel(ctx: dict, iso, zone: dict | None) -> str:
    """One pixel's colour: the land at 0.92 over the sea, on CONTROL its zone over it; what it drew goes to ctx's `seen`."""
    under = SEA
    if iso is not None:
        c = _land(ctx, iso)
        ctx["seen"].add(c)
        under = blend(c, 0.92, SEA)
    if ctx["view"] != "CONTROL" or not zone:
        return under
    colour, op, named = _zone(ctx, zone)
    if op <= 0:
        return under
    ctx["seen"].add(colour)
    out = colour if op >= 1 else blend(colour, op, under)
    if named and op >= SEEN_OP and not (ctx["f"] and zone.get("state") == ctx["cur"] and zone.get("kind") == "held"):   # its own: ITS GROUND BEYOND
        drawn = ctx["named"].setdefault(zone_name(zone), {})
        drawn[out] = drawn.get(out, 0) + 1
    return out


def zone_name(q: dict) -> str:
    """A zone as the legend names it: its map label, a state's ground with the state, ACTIVE ground so marked."""
    label = q.get("label") or gkey(q)
    if q.get("hmc") is not None and q.get("state") and q["state"] not in label:
        label = f"{label} ({q['state']})"
    return f"{label} · ACTIVE" if q.get("kind") == "presence" else label


def legend(ctx: dict) -> list:
    """map.js m.rows, kept to what was drawn (legendRows): [[label, colour], …]."""
    f, seen, nodes = ctx["f"], ctx["seen"], ctx["nodes"]
    if f:
        cur = ctx["cur"]
        rows = [[((nodes.get(cur) or {}).get("name") or cur).upper(), f["accent"]], ["ITS GROUND BEYOND ITS BORDER", f["held"]],
                *[[f"{w} · {k}", c] for w, c, k in f["reach"]],
                *[[f"{name if t == 'MNNA' else t} · {k}", c] for t, name, c, k in f["ties"]]]
        rows = [r for r in rows if r[1] in seen]
    elif ctx["fill"] is not None:
        rows = [r for i, r in enumerate(ctx["legend"]) if (ctx["view"] != "BLOCS" and i < 2) or r[1] in seen]
        return [[label, hexof(c)] for label, c in rows]
    else:
        rows = []
    named = sorted(ctx["named"].items(), key=lambda kv: -sum(kv[1].values()))    # the largest first, in the colour on screen
    return rows + [[name, max(drawn, key=drawn.get)] for name, drawn in named]
