"""De facto control inside a country, drawn here from town-level marks.

Source: Wikipedia's conflict "detailed map" modules (CC BY-SA 4.0, Wikipedia contributors) — every town a mark at
its coordinates, its file name saying who holds it (the module's own legend names each), every edit dated. Drawn
here, never traced: each country is cut into a grid, each grid cell goes to the nearest town's holder, and the edge
of each holder's cells becomes its zone (simplified). The recognised state's own towns draw nothing (the country is
already on the map); every other holder's zone is drawn and says how many towns it rests on and the module's date.

`MODULES` is ours: per module, the countries it is read for and the legend entry that is the state there (None:
every holder drawn — Palestine). Pure (no network): sources.py fetches the modules.
"""
from __future__ import annotations

import json
import math
import re

import numpy as np
from scipy.spatial import cKDTree

from monitor.geo import world

URL = "https://en.wikipedia.org/wiki/Module:{}"
MODULES = {
    "Yemeni Civil War detailed map": {"YEM": "location dot red"},
    "2023 Sudanese Clashes detailed map": {"SDN": "location dot red"},
    "Myanmar Civil War detailed map": {"MMR": "location dot red"},
    "Somali Civil War detailed map": {"SOM": "location dot red", "SOL": "dot yellow ff4"},
    "Mali War detailed map": {"MLI": "location dot red", "BFA": "location dot red", "NER": "location dot red"},
    "Libyan Civil War detailed map": {"LBY": "dot green ff4"},            # the recognised government: Tripoli
    "Syrian Civil War detailed map": {"SYR": "map-dot-grey-68a"},
    "Central African Republic Civil War detailed map": {"CAF": "location dot red"},
    "Ethiopian wars and insurgencies detailed map": {"ETH": "location dot red"},
    "Israeli-Palestinian conflict detailed map": {"ISR": "location dot blue", "PSE": None, "LBN": "map-dot-grey-68a"},
}
CELLS = 200                     # grid cells along a country's longer side: the drawing's resolution, not a rule
COLOURS = {"red": "#e74c3c", "darkred": "#8b1a1a", "lime": "#7cd34a", "green": "#2e8b57", "yellow": "#f1c40f",
           "blue": "#3b82f6", "grey": "#9aa0a6", "lightgrey": "#c8c8c8", "black": "#5a5f66", "purple": "#9b59b6",
           "orange": "#e67e22", "teal": "#14b8a6", "cyan": "#22d3ee", "magenta": "#d946ef", "deeppink": "#ff1493",
           "ochre": "#cc7722", "brown": "#8b5a2b", "pink": "#f472b6", "white": "#e6e6e6"}
_WORDS = sorted(COLOURS, key=len, reverse=True)


def stem(fname: str) -> str:
    """'Dot_green_ff4.svg' → 'dot green ff4' (the legend and the marks spell files differently)."""
    return re.sub(r"\.(svg|png|gif)$", "", fname.strip().lower().replace("_", " "))


def colour(fname: str) -> str | None:
    """The colour a mark file shows: 'Abm-lime-icon.png' → lime; Wikipedia's 0d0 / ff4 green dots are lime."""
    s = stem(fname).replace("dark red", "darkred").replace("gray", "grey")
    if re.search(r"dot green (0d0|ff4)", s):
        return "lime"
    if "dot yellow ff4" in s:
        return "yellow"
    found = [w for w in _WORDS if re.search(rf"(?<![a-z]){w}(?![a-z])", s)]
    return found[0] if found else None


def _is_actor(s: str) -> bool:
    return bool(re.search(r"dot|anim|ctl2", s)) and not re.search(r"\d+x\d+dot", s)


def _shared_mark(s: str) -> bool:
    return bool(re.search(r"anim|ctl2", s))


def _label(text: str) -> str:
    t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    t = re.sub(r"'{2,3}|&nbsp;|<[^>]+>|\b\d+px\b", " ", t)
    t = re.sub(r"^\s*(under (the )?control of (the )?)", "", t.strip(" ;,*:"), flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" ;,*:-")[:90]


def _holder(c: str, leg: dict[str, str]) -> str | None:
    """The one actor dot of a colour (green and lime stand in for each other when the legend has only one)."""
    for want in (c, {"green": "lime", "lime": "green"}.get(c)):
        dots = [k for k in leg if not _shared_mark(k) and colour(k) == want]
        if len(dots) == 1:
            return dots[0]
        if dots:
            return None
    return None


def _shared(s: str, leg: dict[str, str]) -> str | None:
    """'80x80-red-lime-anim' → 'CONTESTED: <red's holder> / <lime's holder>', from the legend's own dots."""
    names = []
    for c in [w for w in re.findall(r"[a-z]+", s.replace("dark red", "darkred")) if w in COLOURS]:
        if (k := _holder(c, leg)) is None:
            return None
        names.append(leg[k].split(" (")[0][:40])
    return f"{'CONTESTED' if 'anim' in s else 'MIXED'}: {' / '.join(names)}" if len(names) >= 2 else None


def legend(text: str) -> dict[str, str]:
    """{file stem: holder} from the module's caption — the dots (and contested / mixed marks) only."""
    cap = re.search(r"caption\s*=\s*\[(=*)\[(.*?)\]\1\]", text, re.S) or re.search(r'caption\s*=\s*"(.*?)"\s*,?\s*\n', text, re.S)
    out = {}
    if cap:
        for f, lab in re.findall(r"\[\[File:([^|\]]+)\|[^\]]*\]\]\s*(?:&nbsp;)?\s*((?:[^\[\n<*;]|\[\[[^\]]+\]\])*)",
                                 cap.group(cap.lastindex)):
            s = stem(f)
            if _is_actor(s) and s not in out:
                out[s] = _label(lab)
    for s in [k for k, v in out.items() if not v]:      # a shared mark the caption shows only as a picture
        if _shared_mark(s) and (lab := _shared(s, out)):
            out[s] = lab
        else:
            del out[s]
    return out


def marks(text: str, leg: dict[str, str]) -> tuple[list[tuple[float, float, str, str]], dict[str, int]]:
    """[(lon, lat, holder's legend stem, town)] — a mark's own file if the legend has it, else the one actor dot of
    its colour (an army base or a peak in the holder's colour), a contested / mixed mark named from its colours;
    `unmatched` counts the files that fit none (adds those shared marks to `leg`)."""
    out, unmatched = [], {}
    for block in re.findall(r"\{[^{}]*\}", text):
        lat = re.search(r"\blat\s*=\s*\"?(-?[\d.]+)", block)
        lon = re.search(r"\blong\s*=\s*\"?(-?[\d.]+)", block)
        mk = re.search(r"\bmark\s*=\s*\"([^\"]+)\"", block)
        if not (lat and lon and mk):
            continue
        s = stem(mk.group(1))
        if s not in leg and _shared_mark(s) and (lab := _shared(s, leg)):
            leg[s] = lab
        key = s if s in leg else None if _shared_mark(s) else _holder(colour(s) or "", leg)
        if key is None:
            unmatched[s] = unmatched.get(s, 0) + 1
            continue
        town = re.search(r"\blabel\s*=\s*\"([^\"]*)\"", block)
        out.append((float(lon.group(1)), float(lat.group(1)), key, _label(town.group(1)) if town else ""))
    return out, unmatched


def parse(raw: bytes) -> dict:
    """The fetched modules ({title: {text, rev}}) → per module its date, legend, marks and unmatched files."""
    out = {}
    for title, m in json.loads(raw).items():
        leg = legend(m["text"])
        pts, unmatched = marks(m["text"], leg)
        out[title] = {"rev": m.get("rev"), "legend": leg, "marks": pts, "unmatched": unmatched}
    return out


# ── drawing ──────────────────────────────────────────────────────────────────

def _rings(iso: str) -> list[list[list[float]]]:
    shapes = json.loads(world.WORLD_JSON.read_text(encoding="utf-8"))["features"]
    g = next((f["geometry"] for f in shapes if f["properties"]["iso"] == iso), None)
    if g is None:
        return []
    polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
    return [ring for poly in polys for ring in poly]


def _inside(px: np.ndarray, py: np.ndarray, rings) -> np.ndarray:
    """Even-odd point-in-polygon for many points at once (holes and islands alike)."""
    inside = np.zeros(px.shape, bool)
    for ring in rings:
        r = np.asarray(ring, float)
        for (a, b), (c, d) in zip(r[:-1], r[1:]):
            if b == d:
                continue
            inside ^= ((b > py) != (d > py)) & (px < (c - a) * (py - b) / (d - b) + a)
    return inside


def _area(ring) -> float:
    return 0.5 * sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring[:-1], ring[1:]))


def trace(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    """The boundary of a grid mask (rows = y up, cols = x) as closed lattice rings: outer rings counter-clockwise,
    holes clockwise (interior always on the left); at a pinch the walk turns left, keeping touching cells apart."""
    h, w = mask.shape
    m = np.pad(mask, 1)
    nxt: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def edge(a, b):
        nxt.setdefault(a, []).append(b)
    for r, c in zip(*np.nonzero(mask)):
        R, C = r + 1, c + 1
        if not m[R - 1, C]:
            edge((c, r), (c + 1, r))
        if not m[R, C + 1]:
            edge((c + 1, r), (c + 1, r + 1))
        if not m[R + 1, C]:
            edge((c + 1, r + 1), (c, r + 1))
        if not m[R, C - 1]:
            edge((c, r + 1), (c, r))
    rings = []
    while nxt:
        start = next(iter(nxt))
        ring, cur, d = [start], start, None
        while cur in nxt:
            outs = nxt[cur]
            if d is not None and len(outs) > 1:     # pinch: prefer the left turn
                outs.sort(key=lambda p: -(d[0] * (p[1] - cur[1]) - d[1] * (p[0] - cur[0])))
            b = outs.pop(0)
            if not outs:
                del nxt[cur]
            d = (b[0] - cur[0], b[1] - cur[1])
            ring.append(b)
            cur = b
            if cur == start:
                break
        rings.append(ring)
    return rings


def zones(title: str, mod: dict) -> list[dict]:
    """GeoJSON features: per country MODULES reads this module for, each non-state holder's ground."""
    feats = []
    for iso, state in MODULES.get(title, {}).items():
        rings = _rings(iso)
        if not rings:
            continue
        pts = [p for p in mod["marks"] if _inside(np.array([p[0]]), np.array([p[1]]), rings)[0]]
        if not pts or all(p[2] == state for p in pts):
            continue
        xs = [x for ring in rings for x, _ in ring]
        ys = [y for ring in rings for _, y in ring]
        x0, y0 = min(xs), min(ys)
        res = max(max(xs) - x0, max(ys) - y0) / CELLS
        W, H = int((max(xs) - x0) / res) + 1, int((max(ys) - y0) / res) + 1
        gx, gy = np.meshgrid(x0 + (np.arange(W) + 0.5) * res, y0 + (np.arange(H) + 0.5) * res)
        ins = _inside(gx, gy, rings)
        k = math.cos(math.radians((y0 + max(ys)) / 2))
        tree = cKDTree([(p[0] * k, p[1]) for p in pts])
        _, idx = tree.query(np.column_stack([gx[ins] * k, gy[ins]]))
        owner = np.full(gx.shape, -1)
        keys = sorted({p[2] for p in pts})
        owner[ins] = [keys.index(pts[i][2]) for i in idx]
        for n, key in enumerate(keys):
            if key == state:
                continue
            polys = []
            for ring in trace(owner == n):
                if (lonlat := world._ring([[x0 + c * res, y0 + r * res] for c, r in ring], res * 0.6)):
                    polys.append(lonlat)
            outer = [p for p in polys if _area(p) > 0]
            holes = [p for p in polys if _area(p) < 0]
            geo = [[o] for o in outer]
            for hole in holes:
                for g in geo:
                    if _inside(np.array([hole[0][0]]), np.array([hole[0][1]]), [g[0]])[0]:
                        g.append(hole)
                        break
            if not geo:
                continue
            c = colour(key)
            feats.append({"type": "Feature", "geometry": {"type": "MultiPolygon", "coordinates": geo},
                          "properties": {"name": mod["legend"].get(key, key), "kind": "contested" if _shared_mark(key) else "held",
                                         "holder": mod["legend"].get(key, key), "claimants": [iso], "backer": None,
                                         "src": "wikipedia", "module": title, "rev": (mod.get("rev") or "")[:10],
                                         "towns": sum(p[2] == key for p in pts), "color": COLOURS.get(c or "", "#c0392b")}})
    return feats
