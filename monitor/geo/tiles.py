"""The map's countries as vector tiles (Mapbox Vector Tile 2.1): outlines precise to a few tens of metres at every
zoom without the browser loading the world's millions of points — MapLibre asks only for the tiles in view and
overzooms past MAXZOOM. Own encoder (stdlib + shapely; geo/pmtiles.py reads tiles back in the tests), stored in one
sqlite file, a tile kept once however many places use it (a country's inside is the same square everywhere)."""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import os
import sqlite3
from pathlib import Path

import numpy as np
import shapely

EXTENT = 4096
BUF = 64                # tile units drawn beyond each edge: neighbouring tiles' fills overlap, no hairline seam
MAXZOOM = 9             # a unit ≈ 19 m at the equator; beyond it MapLibre overzooms
LAT = 85.0511287798     # Web Mercator's edge
FILE = "world_tiles.sqlite"     # in local/geo, written by `python -m monitor geo map`
_VAR = [bytes([i]) if i < 128 else bytes([(i & 0x7F) | 0x80, i >> 7]) for i in range(1 << 14)]


def mercator(g):
    """lon/lat → world units [0, 1]², y down (the tiles' order); cut to Mercator's latitudes first (Antarctica's
    points past them would fold onto one line)."""
    g = shapely.intersection(g, shapely.box(-180, -LAT, 180, LAT))

    def f(a):
        lat = np.radians(np.clip(a[:, 1], -LAT, LAT))
        return np.column_stack([(a[:, 0] + 180) / 360, (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2])
    return shapely.transform(g, f)


def _varint(n: int) -> bytes:
    if n < 1 << 14:
        return _VAR[n]
    out = bytearray()
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def _key(field: int, wire: int) -> bytes:
    return _varint(field << 3 | wire)


def _bytes(field: int, b: bytes) -> bytes:
    return _key(field, 2) + _varint(len(b)) + b


def _uint(field: int, n: int) -> bytes:
    return _key(field, 0) + _varint(n)


def _packed(field: int, ints) -> bytes:
    return _bytes(field, b"".join(map(_varint, ints)))


def _paths(g, kind: int) -> list[np.ndarray]:
    """Integer paths in tile units: repeated points dropped; a polygon's rings closed by the command, its outer ring
    positive by the surveyor's formula (clockwise, y down), holes negative; what rounds to nothing left out."""
    out, parts = [], shapely.get_parts(g)
    while any(p.geom_type.startswith(("Multi", "Geometry")) for p in parts):   # make_valid nests a MultiPolygon in a collection
        parts = shapely.get_parts(parts)
    for part in parts:
        if part.is_empty:                        # snapping to whole units emptied it
            continue
        if kind == 2 and part.geom_type == "LineString":
            p = np.round(shapely.get_coordinates(part)).astype(np.int64)
            p = p[np.r_[True, (np.diff(p, axis=0) != 0).any(axis=1)]]
            if len(p) > 1:
                out.append(p)
        elif kind == 3 and part.geom_type == "Polygon":
            rings = []
            for k, ring in enumerate([part.exterior, *part.interiors]):
                p = np.round(shapely.get_coordinates(ring)[:-1]).astype(np.int64)
                p = p[np.r_[True, (np.diff(p, axis=0) != 0).any(axis=1)]]
                if len(p) > 1 and (p[0] == p[-1]).all():
                    p = p[:-1]
                area = (p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]).sum() if len(p) > 2 else 0
                if area == 0:
                    if k == 0:
                        break                    # the outer ring is gone: its holes too
                    continue
                rings.append(p if (area > 0) == (k == 0) else p[::-1])
            out += rings
    return out


def _commands(paths: list[np.ndarray], closed: bool) -> list[int]:
    cmds, at = [], np.zeros(2, dtype=np.int64)
    for p in paths:
        d = np.diff(np.vstack([at, p]), axis=0)
        z = np.where(d >= 0, d << 1, ((-d) << 1) - 1).tolist()
        cmds += [9, *z[0], 2 | (len(p) - 1) << 3]          # MoveTo 1, LineTo n − 1
        for dx, dy in z[1:]:
            cmds += (dx, dy)
        if closed:
            cmds.append(15)                                   # ClosePath
        at = p[-1]
    return cmds


def encode(layers: dict[str, list[tuple]]) -> bytes:
    """One tile: layers name → [(geometry in tile units, props, id)]; a polygon layer's lines are not drawn."""
    out = []
    for name, feats in layers.items():
        keys, vals, body = {}, {}, []
        for g, props, fid in feats:
            kind = 3 if g.geom_type in ("Polygon", "MultiPolygon", "GeometryCollection") and shapely.area(g) > 0 else 2
            paths = _paths(g, kind)
            if not paths:
                continue
            tags = []
            for k, v in props.items():
                if v is None:
                    continue
                enc = _bytes(1, v.encode("utf-8")) if isinstance(v, str) else _uint(5, int(v))
                tags += [keys.setdefault(k, len(keys)), vals.setdefault(enc, len(vals))]
            body.append(_bytes(2, (_uint(1, fid) if fid is not None else b"") + _packed(2, tags) + _uint(3, kind)
                               + _packed(4, _commands(paths, kind == 3))))
        if body:
            out.append(_bytes(3, _uint(15, 2) + _bytes(1, name.encode("utf-8")) + b"".join(body)
                              + b"".join(_bytes(3, k.encode("utf-8")) for k in keys)
                              + b"".join(_bytes(4, v) for v in vals) + _uint(5, EXTENT)))
    return b"".join(out)


def _clip(items: list[tuple], box: tuple) -> list[tuple]:
    if not items:
        return []
    g = np.array([i[0] for i in items])
    b = shapely.bounds(g)
    near = (b[:, 0] <= box[2]) & (b[:, 2] >= box[0]) & (b[:, 1] <= box[3]) & (b[:, 3] >= box[1])
    out = []
    for i in np.flatnonzero(near):
        try:
            c = shapely.clip_by_rect(g[i], *box)
        except shapely.errors.GEOSException:   # fast, but it refuses a ring rounding left degenerate
            c = shapely.intersection(shapely.make_valid(g[i]), shapely.box(*box))
        if not c.is_empty:
            out.append((c, *items[i][1:]))
    return out


def pyramid(layers: dict[str, list[tuple]], maxzoom: int = MAXZOOM):
    """(z, x, y, tile) for every tile anything touches, z 0 … maxzoom; layers name → [(geometry in world units, props,
    id)]. Each tile is simplified to half a unit and snapped to whole units without a ring crossing itself (rounded
    alone, a narrow bay's two shores crossed: a stray triangle at Monaco). A shape is mended before any cut: a
    square cut out of an outline crossing itself came back inside out (China drawn as open sea). A tile wholly
    inside one feature is a square, and so is all under it."""
    layers = {k: [(shapely.make_valid(g), p, i) for g, p, i in v] for k, v in layers.items()}
    stack, b = [(0, 0, 0, layers)], BUF / EXTENT
    while stack:
        z, x, y, have = stack.pop()
        n = 1 << z
        box = ((x - b) / n, (y - b) / n, (x + 1 + b) / n, (y + 1 + b) / n)
        here = {k: v for k in have if (v := _clip(have[k], box))}
        if not here:
            continue
        everything = [i for v in here.values() for i in v]
        if len(everything) == 1 and shapely.area(everything[0][0]) >= (box[2] - box[0]) * (box[3] - box[1]) * (1 - 1e-9):
            (name,), (g, props, fid) = here, everything[0]
            sq = encode({name: [(shapely.box(-BUF, -BUF, EXTENT + BUF, EXTENT + BUF), props, fid)]})
            for dz in range(maxzoom - z + 1):
                m = 1 << dz
                for xx in range(x * m, (x + 1) * m):
                    for yy in range(y * m, (y + 1) * m):
                        yield z + dz, xx, yy, sq
            continue
        at = np.array([x, y], dtype=float)
        tile = {k: [(shapely.set_precision(shapely.simplify(shapely.transform(g, lambda a: (a * n - at) * EXTENT), 0.5), 1), p, i)
                    for g, p, i in v]
                for k, v in here.items()}
        yield z, x, y, encode(tile)
        if z < maxzoom:
            stack += [(z + 1, 2 * x + dx, 2 * y + dy, here) for dx in (0, 1) for dy in (0, 1)]


def write(path: Path, tiles) -> int:
    """Every tile into one sqlite file (each distinct tile kept once, gzipped), replacing the old file whole."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    seen, n = set(), 0
    with contextlib.closing(sqlite3.connect(tmp)) as db:
        db.execute("CREATE TABLE blobs (h TEXT PRIMARY KEY, data BLOB)")
        db.execute("CREATE TABLE tiles (z INTEGER, x INTEGER, y INTEGER, h TEXT, PRIMARY KEY (z, x, y))")
        for z, x, y, data in tiles:
            h = hashlib.sha1(data).hexdigest()[:16]
            if h not in seen:
                seen.add(h)
                db.execute("INSERT INTO blobs VALUES (?, ?)", (h, gzip.compress(data, 6)))
            db.execute("INSERT INTO tiles VALUES (?, ?, ?, ?)", (z, x, y, h))
            n += 1
        db.commit()
    os.replace(tmp, path)
    return n


def read(path: Path, z: int, x: int, y: int) -> bytes | None:
    """A tile gzipped, None when nothing is there (the open sea)."""
    with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        row = db.execute("SELECT data FROM blobs JOIN tiles USING (h) WHERE z = ? AND x = ? AND y = ?", (z, x, y)).fetchone()
    return row[0] if row else None
