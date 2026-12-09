"""GEO's map as a grid of pixels, for a client that cannot draw vector shapes (the TUI): which country and which zone
cover each pixel of a box, run-length coded per row. The box is the world, or the one round a country's largest piece
(Alaska, an overseas islet never stretch it), padded and widened to the grid's aspect: an equirectangular grid whose
x is scaled by the cosine of its middle latitude, so pixels are square on the ground there."""

from __future__ import annotations

import json
import math
import threading
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import box as shape_box, shape

from monitor.geo import model, sources, world

WORLD_FILE: Path = world.WORLD_JSON
AREAS_FILE: Path | None = None          # None: sources.GEO_DIR / model.AREAS_FILE, read when asked (tests move GEO_DIR)
WORLD_BOX = (-180.0, -58.0, 180.0, 84.0)
MIN_SPAN = 8.0                          # ° on the ground, each way: a small country keeps its neighbours in sight
PAD = 0.25                              # of the piece's span, each side
TOL = 0.01                              # ° the shapes are simplified by (a pixel is ≥ 0.02° at the closest box)
ZONE_KINDS = {"held", "presence", "contested", "self", "buffer"}   # fronts are lines: no ground

_lock = threading.Lock()
_paint_lock = threading.Lock()           # GEOS readies a prepared shape on first use unlocked: two at once crashed the process
_kept: dict = {}                         # path → (mtime, shapes)


def _load(path: Path, read):
    """`read(features)` of the file, kept until the file changes."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    with _lock:
        hit = _kept.get(str(path))
        if hit and hit[0] == mtime:
            return hit[1]
        feats = json.loads(path.read_text(encoding="utf-8")).get("features") or []
        out = read(feats)
        _kept[str(path)] = (mtime, out)
        return out


def _polygonal(g):
    return g.geom_type in ("Polygon", "MultiPolygon") and not g.is_empty


def _countries(feats) -> dict:
    isos, mc, geoms, piece = [], {}, [], {}
    for f in feats:
        p, g = f.get("properties") or {}, shape(f["geometry"])
        if not p.get("iso") or not _polygonal(g):
            continue
        isos.append(p["iso"])
        mc[p["iso"]] = p.get("mc")
        parts = list(g.geoms) if g.geom_type == "MultiPolygon" else [g]
        piece[p["iso"]] = max(parts, key=lambda x: x.area).bounds
        geoms.append(shapely.simplify(g, TOL, preserve_topology=True))
    shapely.prepare(geoms)
    return {"isos": isos, "mc": mc, "geoms": geoms, "tree": shapely.STRtree(geoms), "piece": piece}


def _zones(feats) -> dict:
    props, geoms = [], []
    for f in feats:
        p = f.get("properties") or {}
        if p.get("kind") not in ZONE_KINDS or not f.get("geometry"):
            continue
        g = shape(f["geometry"])
        if not _polygonal(g):
            continue
        g_ = next((p[k] for k in ("org", "holder", "name") if p.get(k) is not None), "")   # map.js GKEY: the group
        props.append({**{k: p.get(k) for k in ("kind", "hmc", "fc", "state")}, "claimants": p.get("claimants") or [],
                      "g": g_, "backer": p.get("backer"), "label": p.get("label") or p.get("name") or g_})
        geoms.append(shapely.simplify(g, TOL, preserve_topology=True))
    shapely.prepare(geoms)
    return {"props": props, "geoms": geoms, "tree": shapely.STRtree(geoms)}


def frame(w: int, h: int, piece=None) -> tuple:
    """(lon0, lat0, lon1, lat1): the world, or `piece`'s bounds padded, at least MIN_SPAN each way, then widened (never
    shrunk) until its ground width over its height is w / h."""
    if piece is None:
        lon0, lat0, lon1, lat1 = WORLD_BOX
    else:
        x0, y0, x1, y1 = piece
        dx, dy = (x1 - x0) * PAD, (y1 - y0) * PAD
        lon0, lat0, lon1, lat1 = x0 - dx, y0 - dy, x1 + dx, y1 + dy
    cx, cy = (lon0 + lon1) / 2, (lat0 + lat1) / 2
    k = max(math.cos(math.radians(cy)), 0.05)
    width, height = (lon1 - lon0) * k, lat1 - lat0
    if piece is not None:
        width, height = max(width, MIN_SPAN), max(height, MIN_SPAN)
    if width / height < w / h:
        width = height * w / h
    else:
        height = width * h / w
    return (cx - width / k / 2, cy - height / 2, cx + width / k / 2, cy + height / 2)


def _paint(shapes: dict, xs, ys) -> np.ndarray:
    """Per point the index of the shape holding it, −1 where none; where shapes overlap the smallest wins."""
    out, geoms = np.full(xs.shape, -1, dtype=np.int32), shapes["geoms"]
    if not len(geoms):
        return out
    hits = shapes["tree"].query(shape_box(xs.min(), ys.min(), xs.max(), ys.max()))
    for i in sorted(hits, key=lambda i: -geoms[i].area):       # largest first: a smaller one painted after wins
        x0, y0, x1, y1 = geoms[i].bounds
        m = (xs >= x0) & (xs <= x1) & (ys >= y0) & (ys <= y1)
        if m.any():
            inside = shapely.contains_xy(geoms[i], xs[m], ys[m])
            sel = np.flatnonzero(m)[inside]
            out[sel] = i
    return out


def _runs(idx: np.ndarray) -> list:
    rows = []
    for r in idx:
        cut = np.flatnonzero(np.diff(r)) + 1
        starts = np.concatenate(([0], cut))
        ends = np.concatenate((cut, [len(r)]))
        rows.append([[int(r[s]), int(e - s)] for s, e in zip(starts, ends)])
    return rows


def grid(w: int, h: int, fit: str | None = None, world_file: Path | None = None, areas_file: Path | None = None) -> dict:
    """{w, h, box, isos, mc, c, zones, z}: c / z = h rows of [index, run] (−1 = sea / no zone) into isos / zones."""
    cs = _load(Path(world_file or WORLD_FILE), _countries) or {"isos": [], "mc": {}, "geoms": [], "piece": {}}
    zs = _load(Path(areas_file or AREAS_FILE or sources.GEO_DIR / model.AREAS_FILE), _zones) or {"props": [], "geoms": []}
    lon0, lat0, lon1, lat1 = frame(w, h, cs["piece"].get(fit) if fit else None)
    xs = lon0 + (np.arange(w) + 0.5) * (lon1 - lon0) / w
    ys = lat1 - (np.arange(h) + 0.5) * (lat1 - lat0) / h
    gx, gy = np.meshgrid((xs + 180) % 360 - 180, ys)      # a box past 180° wraps round (Chukotka beside Russia)
    with _paint_lock:
        c = _paint(cs, gx.ravel(), gy.ravel()).reshape(h, w)
        z = _paint(zs, gx.ravel(), gy.ravel()).reshape(h, w)
    far = np.abs(xs - (lon0 + lon1) / 2) > 180          # a box wider than the world: the world once, sea beyond
    c[:, far] = z[:, far] = -1
    seen = np.unique(z[z >= 0])                 # only the zones in the box travel, renumbered
    z = np.where(z >= 0, np.searchsorted(seen, z), -1)
    return {"w": w, "h": h, "box": [lon0, lat0, lon1, lat1], "isos": cs["isos"], "mc": cs["mc"], "c": _runs(c),
            "zones": [zs["props"][i] for i in seen], "z": _runs(z)}
