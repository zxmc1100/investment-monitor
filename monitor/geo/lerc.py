"""Esri LERC2 (Lerc2 v3–v6, one band): the raw-value tiles ArcGIS tiled imagery serves (the ship-density layer's).
Decoding only, numpy + struct, after Esri's open specification (github.com/Esri/lerc, Apache 2.0). Pure."""
from __future__ import annotations

import struct

import numpy as np

# Lerc2 data types → numpy, and the narrower type a block's offset may be stored in (its byte's bits 6–7)
DTYPES = ["i1", "u1", "<i2", "<u2", "<i4", "<u4", "<f4", "<f8"]
NARROW = {0: [0] * 4, 1: [1] * 4, 2: [2, 1, 0, 0], 3: [3, 1, 1, 1], 4: [4, 3, 2, 1], 5: [5, 3, 1, 1],
          6: [6, 2, 1, 1], 7: [7, 6, 4, 2]}


class LercError(ValueError):
    pass


def _rle(buf: bytes, n: int) -> bytes:
    """Esri's run-length bytes: a count > 0 copies that many, < 0 repeats the next byte, −32768 ends."""
    out, i = bytearray(), 0
    while len(out) < n:
        (c,) = struct.unpack_from("<h", buf, i)
        i += 2
        if c == -32768:
            break
        if c > 0:
            out += buf[i:i + c]
            i += c
        else:
            out += bytes([buf[i]]) * -c
            i += 1
    return bytes(out[:n])


def _unstuff(buf: bytes, i: int, n: int, bits: int) -> tuple[np.ndarray, int]:
    """n values of `bits` bits, packed low bit first in little-endian 32-bit words (Lerc2 v3+)."""
    if bits == 0:
        return np.zeros(n, np.uint64), i
    total = n * bits
    tail = (total & 31) and 4 - (((total & 31) + 7) >> 3)
    used = ((total + 31) // 32) * 4 - tail
    words = np.frombuffer(buf[i:i + used] + b"\0" * tail, "<u4").astype(np.uint64)
    pos = np.arange(n, dtype=np.uint64) * bits
    w, s = pos // 32, pos % 32
    lo = words[w] >> s
    hi = np.where(s + bits > 32, words[np.minimum(w + 1, len(words) - 1)] << (np.uint64(32) - s), 0)
    return (lo | hi) & np.uint64((1 << bits) - 1), i + used


def _bitstuffed(buf: bytes, i: int) -> tuple[np.ndarray, int]:
    b = buf[i]
    i += 1
    nb = 4 if b >> 6 == 0 else 3 - (b >> 6)
    lut, bits = b & 32, b & 31
    n = int.from_bytes(buf[i:i + nb], "little")
    i += nb
    if not lut:
        return _unstuff(buf, i, n, bits)
    k = buf[i] - 1
    i += 1
    table, i = _unstuff(buf, i, k, bits)
    idx, i = _unstuff(buf, i, n, max(1, k.bit_length()))
    return np.concatenate([[0], table]).astype(np.uint64)[idx.astype(np.int64)], i


def decode(buf: bytes) -> np.ma.MaskedArray:
    """A Lerc2 blob → its (rows, cols) values, masked where it has none."""
    if buf[:6] != b"Lerc2 ":
        raise LercError("not a Lerc2 blob")
    (ver,) = struct.unpack_from("<i", buf, 6)
    if not 3 <= ver <= 6:
        raise LercError(f"Lerc2 version {ver}")
    i = 14                                             # key, version, checksum
    n_ints = 8 if ver >= 6 else 7 if ver >= 4 else 6
    ints = struct.unpack_from(f"<{n_ints}i", buf, i)
    i += 4 * n_ints
    rows, cols = ints[0], ints[1]
    depth = ints[2] if ver >= 4 else 1
    valid, block, dt = ints[-5 if ver >= 6 else -4], ints[-4 if ver >= 6 else -3], ints[-2 if ver >= 6 else -1]
    if ver >= 6:
        i += 4                                         # no-data flags
    n_dbls = 5 if ver >= 6 else 3
    max_err, zmin, zmax = struct.unpack_from(f"<{n_dbls}d", buf, i)[:3]
    i += 8 * n_dbls
    if depth != 1:
        raise LercError("more than one value a pixel")
    (mask_bytes,) = struct.unpack_from("<i", buf, i)
    i += 4
    if mask_bytes > 0:
        bits = np.unpackbits(np.frombuffer(_rle(buf[i:i + mask_bytes], (rows * cols + 7) // 8), np.uint8))
        mask = bits[:rows * cols].reshape(rows, cols).astype(bool)
        i += mask_bytes
    else:
        mask = np.full((rows, cols), valid == rows * cols)
    out = np.zeros((rows, cols), np.float64)
    if valid == 0:
        return np.ma.masked_array(out, ~mask)
    if zmin == zmax:                                   # one value: the blob ends here (before any band ranges)
        out[:] = zmin
        return np.ma.masked_array(out, ~mask)
    if ver >= 4:
        size = np.dtype(DTYPES[dt]).itemsize
        lo = np.frombuffer(buf, DTYPES[dt], 1, i)[0]
        hi = np.frombuffer(buf, DTYPES[dt], 1, i + size)[0]
        i += 2 * size
        if lo == hi:
            out[:] = lo
            return np.ma.masked_array(out, ~mask)
    one_sweep = buf[i]
    i += 1
    if one_sweep:
        vals = np.frombuffer(buf, DTYPES[dt], int(mask.sum()), i)
        out[mask] = vals
        return np.ma.masked_array(out, ~mask)
    if dt <= 1:
        i += 1                                         # Huffman flag: never set for the types read here
        if buf[i - 1]:
            raise LercError("Huffman-coded bytes")
    pattern = 14 if ver >= 5 else 15
    for r0 in range(0, rows, block):
        for c0 in range(0, cols, block):
            m = mask[r0:r0 + block, c0:c0 + block]
            flag = buf[i]
            i += 1
            if (flag >> 2) & pattern != (c0 >> 3) & pattern:   # bits 2–5 (v5+: 3–5, bit 2 = deltas between bands)
                raise LercError(f"block ({r0}, {c0}) fails its integrity code")
            kind, narrow = flag & 3, flag >> 6
            tile = out[r0:r0 + block, c0:c0 + block]
            if kind == 2:                              # all zero
                continue
            if kind == 0:                              # raw values
                k = int(m.sum())
                tile[m] = np.frombuffer(buf, DTYPES[dt], k, i)
                i += k * np.dtype(DTYPES[dt]).itemsize
                continue
            t = NARROW[dt][narrow]
            offset = float(np.frombuffer(buf, DTYPES[t], 1, i)[0])
            i += np.dtype(DTYPES[t]).itemsize
            if kind == 3:                              # constant
                tile[m] = offset
                continue
            q, i = _bitstuffed(buf, i)
            v = offset + q[:int(m.sum())].astype(np.float64) * 2 * max_err
            tile[m] = np.minimum(v, zmax)
    if i != len(buf) and buf[i:].strip(b"\0"):
        raise LercError(f"{len(buf) - i} bytes left over")
    return np.ma.masked_array(out, ~mask)
