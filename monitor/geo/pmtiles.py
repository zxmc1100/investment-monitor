"""PMTiles v3 archives of Mapbox Vector Tiles → shapely features, standard library only (as geo/lerc.py: own decoder).

pmtiles: a 127-byte header, varint directories (tile id = the Hilbert index of z/x/y), leaf directories one level down.
MVT: protobuf layers of features — geometry as MoveTo/LineTo/ClosePath commands with zigzag deltas in tile units."""

from __future__ import annotations

import gzip
import json
import math
import struct

import shapely
from shapely.geometry import LineString, Polygon

COMPRESSION = {1: lambda b: b, 2: gzip.decompress}     # none, gzip (brotli / zstd: no archive of ours uses them)


def _varint(b: bytes, i: int) -> tuple[int, int]:
    v = s = 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 0x7F) << s
        if c < 0x80:
            return v, i
        s += 7


def header(b: bytes) -> dict:
    if b[:7] != b"PMTiles" or b[7] != 3:
        raise ValueError("not a PMTiles v3 archive")
    q = struct.unpack_from("<11Q", b, 8)
    h = dict(zip(("root_off", "root_len", "meta_off", "meta_len", "leaf_off", "leaf_len", "data_off", "data_len",
                  "addressed", "entries", "contents"), q))
    h.update(internal=b[97], tiles=b[98], type=b[99], minzoom=b[100], maxzoom=b[101])
    return h


def _directory(raw: bytes) -> list[tuple[int, int, int, int]]:
    """[(tile id, run length, offset, length)] — run length 0 = a leaf directory."""
    n, i = _varint(raw, 0)
    cols = []
    for _ in range(4):
        col = []
        for _ in range(n):
            v, i = _varint(raw, i)
            col.append(v)
        cols.append(col)
    ids, runs, lens, offs = cols
    out, tid, last = [], 0, None
    for k in range(n):
        tid += ids[k]
        off = last[2] + last[3] if offs[k] == 0 and k > 0 else offs[k] - 1
        last = (tid, runs[k], off, lens[k])
        out.append(last)
    return out


def _zxy(tid: int) -> tuple[int, int, int]:
    z, acc = 0, 0
    while acc + 4 ** z <= tid:
        acc += 4 ** z
        z += 1
    n, d, x, y, s = 1 << z, tid - acc, 0, 0, 1
    while s < n:                                    # Hilbert index → x, y
        rx = 1 & (d // 2)
        ry = 1 & (d ^ rx)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        x += s * rx
        y += s * ry
        d //= 4
        s *= 2
    return z, x, y


def tiles(b: bytes, zoom: int | None = None):
    """Yield (z, x, y, tile bytes) of one zoom level (the archive's deepest by default)."""
    h = header(b)
    zoom = h["maxzoom"] if zoom is None else zoom
    un, tile_un = COMPRESSION[h["internal"]], COMPRESSION[h["tiles"]]

    def walk(off, length, leaf):
        for tid, run, o, n in _directory(un(b[off:off + length])):
            if run == 0:
                yield from walk(h["leaf_off"] + o, n, True)
                continue
            for r in range(run):
                z, x, y = _zxy(tid + r)
                if z == zoom:
                    yield z, x, y, tile_un(b[h["data_off"] + o:h["data_off"] + o + n])
    yield from walk(h["root_off"], h["root_len"], False)


def metadata(b: bytes) -> dict:
    h = header(b)
    raw = COMPRESSION[h["internal"]](b[h["meta_off"]:h["meta_off"] + h["meta_len"]])
    return json.loads(raw) if raw else {}


def _fields(b: bytes):
    i = 0
    while i < len(b):
        key, i = _varint(b, i)
        f, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif wt == 5:
            v, i = b[i:i + 4], i + 4
        elif wt == 1:
            v, i = b[i:i + 8], i + 8
        else:
            raise ValueError(f"wire type {wt}")
        yield f, wt, v


def _packed(b: bytes) -> list[int]:
    out, i = [], 0
    while i < len(b):
        v, i = _varint(b, i)
        out.append(v)
    return out


def _value(b: bytes):
    for f, _, v in _fields(b):
        if f == 1:
            return v.decode("utf-8")
        if f == 2:
            return struct.unpack("<f", v)[0]
        if f == 3:
            return struct.unpack("<d", v)[0]
        if f in (4, 5):
            return v
        if f == 6:
            return (v >> 1) ^ -(v & 1)
        if f == 7:
            return bool(v)
    return None


def _rings(geom: list[int]) -> list[list[tuple[int, int]]]:
    rings, cur, x, y, i = [], [], 0, 0, 0
    while i < len(geom):
        cmd, n = geom[i] & 7, geom[i] >> 3
        i += 1
        if cmd == 7:
            if cur:
                rings.append(cur)
            cur = []
            continue
        for _ in range(n):
            dx, dy = geom[i], geom[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if cmd == 1 and cur:
                rings.append(cur)
                cur = []
            cur.append((x, y))
    if cur:
        rings.append(cur)
    return rings


def _signed(r) -> float:
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(r, r[1:] + r[:1])) / 2


def decode(tile: bytes, z: int, x: int, y: int) -> list[dict]:
    """A vector tile's features: {layer, props, geometry (lon/lat shapely)}; polygons and lines (points left out)."""
    out = []
    for f, _, layer in _fields(tile):
        if f != 3:
            continue
        name, keys, vals, feats, extent = "", [], [], [], 4096
        for g, _, v in _fields(layer):
            if g == 1:
                name = v.decode("utf-8")
            elif g == 2:
                feats.append(v)
            elif g == 3:
                keys.append(v.decode("utf-8"))
            elif g == 4:
                vals.append(_value(v))
            elif g == 5:
                extent = v
        n = 1 << z

        def ll(px, py):
            lon = (x + px / extent) / n * 360 - 180
            return lon, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + py / extent) / n))))

        for feat in feats:
            tags, kind, geom = [], 0, []
            for g, _, v in _fields(feat):
                if g == 2:
                    tags = _packed(v)
                elif g == 3:
                    kind = v
                elif g == 4:
                    geom = _packed(v)
            props = {keys[tags[k]]: vals[tags[k + 1]] for k in range(0, len(tags) - 1, 2)}
            rings = _rings(geom)
            if kind == 3:
                polys = []
                for r in rings:
                    if len(r) < 3:
                        continue
                    if _signed(r) > 0 or not polys:          # exterior (clockwise with y down)
                        polys.append([r, []])
                    else:
                        polys[-1][1].append(r)
                shape = shapely.make_valid(shapely.union_all([Polygon([ll(*p) for p in e], [[ll(*p) for p in h] for h in hs])
                                                              for e, hs in polys])) if polys else None
            elif kind == 2:
                shape = shapely.union_all([LineString([ll(*p) for p in r]) for r in rings if len(r) > 1]) if rings else None
            else:
                continue
            if shape is not None and not shape.is_empty:
                out.append({"layer": name, "props": props, "geometry": shape})
    return out
