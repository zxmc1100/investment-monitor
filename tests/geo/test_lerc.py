import struct

import numpy as np
import pytest

from monitor.geo import lerc, model


def _blob(mask_rle: bytes = b"", valid: int = 192) -> bytes:
    """An 8 × 24 Lerc2 v6 int image: block 0 constant 7, block 1 100 + k bit-stuffed (6 bits), block 2 zeros."""
    n1 = 64 if valid == 192 else 56
    stuffed = sum(k << (6 * k) for k in range(n1)).to_bytes((6 * n1 + 7) // 8, "little")
    tiles = (bytes([(3 << 6) | (0 << 2) | 3, 7])                               # const, offset as uint8, code 0
             + bytes([(0 << 6) | (0 << 2) | 1]) + struct.pack("<i", 100)       # stuffed, offset int32, code (8>>3)&14 = 0
             + bytes([(2 << 6) | 6, n1]) + stuffed
             + bytes([(2 << 2) | 2]))                                          # zeros, code (16>>3)&14 = 2
    body = (struct.pack("<i", len(mask_rle)) + mask_rle + struct.pack("<ii", 0, 163) + b"\0" + tiles)
    head = struct.pack("<8i", 8, 24, 1, valid, 8, 0, 4, 0) + b"\0" * 4 + struct.pack("<5d", 0.5, 0, 163, 0, 0)
    return b"Lerc2 " + struct.pack("<iI", 6, 0) + head + body


def test_lerc2_blocks_constant_bit_stuffed_and_zero():
    a = lerc.decode(_blob())
    assert a.count() == 192 and (a[:, :8] == 7).all() and (a[:, 16:] == 0).all()
    assert (a[:, 8:16] == 100 + np.arange(64).reshape(8, 8)).all()


def test_lerc2_mask_leaves_its_pixels_out():
    rle = struct.pack("<hB", -3, 0) + struct.pack("<hB", -21, 255) + struct.pack("<h", -32768)   # row 0 empty
    a = lerc.decode(_blob(rle, 168))
    assert a.mask[0].all() and not a.mask[1:].any()
    assert (a[1:, 8:16] == 100 + np.arange(56).reshape(7, 8)).all()


def test_lerc2_one_value_ends_after_its_mask():
    """A tile with one value (one ship somewhere) stops after the mask: no band ranges, no blocks."""
    rle = struct.pack("<hB", 1, 0x80) + struct.pack("<hB", -23, 0) + struct.pack("<h", -32768)   # pixel (0, 0) alone
    head = struct.pack("<8i", 8, 24, 1, 1, 8, 0, 4, 0) + b"\0" * 4 + struct.pack("<5d", 0.5, 42, 42, 0, 0)
    a = lerc.decode(b"Lerc2 " + struct.pack("<iI", 6, 0) + head + struct.pack("<i", len(rle)) + rle)
    assert a.count() == 1 and a[0, 0] == 42


def test_lerc2_refuses_a_block_out_of_place():
    bad = bytearray(_blob())
    bad[bad.index(bytes([(2 << 2) | 2]), 100)] = 2                              # zeros block now claims code 0
    with pytest.raises(lerc.LercError):
        lerc.decode(bytes(bad))


def test_the_density_picture_puts_a_lane_where_it_is_and_drops_stray_ships():
    g = np.full((17, 36), np.nan, np.float32)
    g[8, 18] = 1e6                                                              # 5°N–5°S east of Greenwich: a lane
    g[8, 10:13] = 1e3                                                           # a quieter sea west of it
    g[2:6, 2:6] = 1                                                             # a stray ship's cells
    pic = model.density_picture({"origin": [-180, 85], "res": 10, "grid": g}, px=360)
    assert pic[180, 181, 3] == 255 and pic[50:60, 20:60, 3].max() == 0
    assert model._png(pic)[:8] == b"\x89PNG\r\n\x1a\n"


def test_the_audit_counts_every_source():
    """A source the audit cannot count reads MISSING on SOURCES however well it fetched (six once did)."""
    import inspect
    from monitor.geo import sources
    body = inspect.getsource(model.audit).split("count = {", 1)[1].split("out = []", 1)[0]
    assert [s for s in sources.SOURCES if f'"{s}":' not in body] == []


def test_the_density_smoothing_spreads_a_sample_over_its_window():
    a = np.zeros((5, 6)); a[0, 0] = 9; a[2, 3] = 9
    b = model._box(a, 1)
    assert b.shape == a.shape and b[1, 1] == 1 and b[0, 0] == 1 and b[2, 3] == 1 and b[4, 5] == 0 and b.sum() == 13
