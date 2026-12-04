#!/usr/bin/env python3
"""Generate packaging/windows/xemfg.ico from the shapes of the project SVG.

The icon is a deterministic rasterisation of the terminal glyph in
``packaging/appimage/xemfg-helper.svg``. It is built here without third-party
dependencies so the .ico can be regenerated on any machine:

    python packaging/windows/make-icon.py

The output is a multi-size Windows icon (16, 24, 32, 48, 64, 128, 256 pixels).
Small sizes are stored as 32-bit BMP entries; 256 is stored as PNG, which is the
conventional layout that Windows Explorer and Inno Setup accept.

This is a provisional icon: it reproduces the existing artwork closely enough to
build and test the packaging, but the release checklist still requires the
project owner to approve the final icon (see README.md).
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

# Colours from packaging/appimage/xemfg-helper.svg.
OUTER = (0x1B, 0x1F, 0x2A, 255)
INNER = (0x11, 0x15, 0x1D, 255)
BORDER = (0x3A, 0x41, 0x52, 255)
RED = (0xFF, 0x6B, 0x6B, 255)
YELLOW = (0xFF, 0xD1, 0x66, 255)
GREEN = (0x5E, 0xE0, 0xA0, 255)
WHITE = (0xE6, 0xED, 0xF3, 255)

SIZES = (16, 24, 32, 48, 64, 128, 256)
SUPERSAMPLE = 4


def in_rounded_rect(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float) -> bool:
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    cx = min(max(x, x0 + r), x1 - r)
    cy = min(max(y, y0 + r), y1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def in_circle(x: float, y: float, cx: float, cy: float, r: float) -> bool:
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def distance_to_segment(x: float, y: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return math.hypot(x - ax, y - ay)
    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length_sq))
    return math.hypot(x - (ax + t * dx), y - (ay + t * dy))


def in_ring(x: float, y: float, x0: float, y0: float, x1: float, y1: float, r: float, width: float) -> bool:
    half = width / 2.0
    outer = in_rounded_rect(x, y, x0 - half, y0 - half, x1 + half, y1 + half, r + half)
    inner = in_rounded_rect(x, y, x0 + half, y0 + half, x1 - half, y1 - half, max(0.0, r - half))
    return outer and not inner


def render(size: int) -> bytes:
    """Return RGBA bytes for one icon size."""
    scale = SUPERSAMPLE
    hi = size * scale
    unit = hi / 256.0
    # RGBA accumulation buffer at supersampled resolution.
    pixels = bytearray(hi * hi * 4)

    def put(x: int, y: int, colour: tuple[int, int, int, int]) -> None:
        off = (y * hi + x) * 4
        pixels[off : off + 4] = bytes(colour)

    for py in range(hi):
        y = (py + 0.5) / unit
        for px in range(hi):
            x = (px + 0.5) / unit
            colour = None
            if in_rounded_rect(x, y, 8, 8, 248, 248, 48):
                colour = OUTER
            if in_rounded_rect(x, y, 24, 40, 232, 216, 18):
                colour = INNER
            if in_ring(x, y, 24, 40, 232, 216, 18, 6):
                colour = BORDER
            if in_circle(x, y, 48, 62, 6):
                colour = RED
            elif in_circle(x, y, 68, 62, 6):
                colour = YELLOW
            elif in_circle(x, y, 88, 62, 6):
                colour = GREEN
            if distance_to_segment(x, y, 64, 104, 104, 134) <= 7 or \
               distance_to_segment(x, y, 104, 134, 64, 164) <= 7:
                colour = GREEN
            if in_rounded_rect(x, y, 124, 152, 196, 166, 7):
                colour = WHITE
            if colour is not None:
                put(px, py, colour)

    # Box-filter down to the requested size.
    out = bytearray(size * size * 4)
    for y in range(size):
        for x in range(size):
            r = g = b = a = 0
            for sy in range(scale):
                row = ((y * scale + sy) * hi + x * scale) * 4
                for sx in range(scale):
                    off = row + sx * 4
                    r += pixels[off]
                    g += pixels[off + 1]
                    b += pixels[off + 2]
                    a += pixels[off + 3]
            count = scale * scale
            off = (y * size + x) * 4
            out[off] = r // count
            out[off + 1] = g // count
            out[off + 2] = b // count
            out[off + 3] = a // count
    return bytes(out)


def png_chunk(tag: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)


def encode_png(size: int, rgba: bytes) -> bytes:
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)  # filter: none
        raw.extend(rgba[y * stride : (y + 1) * stride])
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + png_chunk(b"IEND", b"")
    )


def encode_bmp(size: int, rgba: bytes) -> bytes:
    """32-bit BMP DIB for an ICO entry, with the legacy AND mask."""
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, size * size * 4, 0, 0, 0, 0)
    body = bytearray()
    for y in range(size - 1, -1, -1):
        for x in range(size):
            r, g, b, a = rgba[(y * size + x) * 4 : (y * size + x) * 4 + 4]
            # Windows expects premultiplied BGRA in .ico BMP entries only for
            # some consumers; plain BGRA is what Explorer and Inno accept.
            body.extend((b, g, r, a))
    mask_stride = ((size + 31) // 32) * 4
    body.extend(b"\x00" * (mask_stride * size))
    return header + bytes(body)


def build_ico(path: Path) -> None:
    entries: list[tuple[int, bytes]] = []
    for size in SIZES:
        rgba = render(size)
        if size >= 256:
            payload = encode_png(size, rgba)
        else:
            payload = encode_bmp(size, rgba)
        entries.append((size, payload))

    out = bytearray(struct.pack("<HHH", 0, 1, len(entries)))
    offset = 6 + 16 * len(entries)
    directory = bytearray()
    for size, payload in entries:
        width = 0 if size >= 256 else size
        height = 0 if size >= 256 else size
        directory.extend(
            struct.pack("<BBBBHHII", width, height, 0, 0, 1, 32, len(payload), offset)
        )
        offset += len(payload)
    out.extend(directory)
    for _, payload in entries:
        out.extend(payload)
    path.write_bytes(bytes(out))
    print(f"wrote {path} ({len(out)} bytes, sizes {', '.join(str(s) for s in SIZES)})")


def main(argv: list[str]) -> int:
    target = Path(argv[1]) if len(argv) > 1 else Path(__file__).with_name("xemfg.ico")
    build_ico(target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
