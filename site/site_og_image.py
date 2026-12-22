# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: site/site_og_image.py
#   commit: 5122456354e3ca421966a8ebd72bc97bb2803def
#   adapted: drawn with the standard library alone (this board's build has no numpy); the decoder board's title,
#     subtitle and labels, and a decoding graph in place of the Pareto frontier and circuit; the glyphs are unchanged
"""The 1200x630 preview card (og-image.png) that chat and social media show for a link to the board.

It is drawn at build time, so no image is committed. It carries no result, so it never goes out of date.
"""

import functools
import math
import struct
import zlib

WIDTH = 1200
HEIGHT = 630

# Clean geometric stroke glyphs on a (0..1, 0..1) unit cell (y=0 top, y=1 bottom).
_GLYPHS = {
    "A": [((0.0, 1.0), (0.5, 0.0), (1.0, 1.0)), ((0.18, 0.66), (0.82, 0.66))],
    "B": [((0.0, 0.0), (0.0, 1.0), (0.72, 1.0), (0.95, 0.86), (0.95, 0.64), (0.72, 0.50), (0.0, 0.50)),
          ((0.0, 0.0), (0.66, 0.0), (0.88, 0.13), (0.88, 0.37), (0.66, 0.50))],
    "C": [((0.95, 0.18), (0.76, 0.0), (0.28, 0.0), (0.05, 0.22), (0.05, 0.78), (0.28, 1.0), (0.76, 1.0), (0.95, 0.82))],
    "D": [((0.0, 0.0), (0.0, 1.0), (0.58, 1.0), (0.92, 0.78), (0.92, 0.22), (0.58, 0.0), (0.0, 0.0))],
    "E": [((0.92, 0.0), (0.0, 0.0), (0.0, 1.0), (0.92, 1.0)), ((0.0, 0.50), (0.76, 0.50))],
    "F": [((0.92, 0.0), (0.0, 0.0), (0.0, 1.0)), ((0.0, 0.50), (0.74, 0.50))],
    "G": [((0.94, 0.18), (0.74, 0.0), (0.26, 0.0), (0.05, 0.22), (0.05, 0.78), (0.26, 1.0), (0.78, 1.0), (0.95, 0.80),
           (0.95, 0.52), (0.54, 0.52))],
    "H": [((0.0, 0.0), (0.0, 1.0)), ((1.0, 0.0), (1.0, 1.0)), ((0.0, 0.50), (1.0, 0.50))],
    "I": [((0.18, 0.0), (0.82, 0.0)), ((0.50, 0.0), (0.50, 1.0)), ((0.18, 1.0), (0.82, 1.0))],
    "J": [((0.20, 0.0), (0.92, 0.0)), ((0.72, 0.0), (0.72, 0.78), (0.52, 1.0), (0.22, 1.0), (0.04, 0.82))],
    "K": [((0.0, 0.0), (0.0, 1.0)), ((0.95, 0.0), (0.0, 0.56)), ((0.30, 0.39), (0.98, 1.0))],
    "L": [((0.0, 0.0), (0.0, 1.0), (0.92, 1.0))],
    "M": [((0.0, 1.0), (0.0, 0.0), (0.50, 0.58), (1.0, 0.0), (1.0, 1.0))],
    "N": [((0.0, 1.0), (0.0, 0.0), (1.0, 1.0), (1.0, 0.0))],
    "O": [((0.26, 0.0), (0.74, 0.0), (0.96, 0.22), (0.96, 0.78), (0.74, 1.0), (0.26, 1.0), (0.04, 0.78),
           (0.04, 0.22), (0.26, 0.0))],
    "P": [((0.0, 1.0), (0.0, 0.0), (0.68, 0.0), (0.94, 0.16), (0.94, 0.40), (0.68, 0.56), (0.0, 0.56))],
    "Q": [((0.26, 0.0), (0.74, 0.0), (0.96, 0.22), (0.96, 0.78), (0.74, 1.0), (0.26, 1.0), (0.04, 0.78),
           (0.04, 0.22), (0.26, 0.0)), ((0.64, 0.72), (1.02, 1.04))],
    "R": [((0.0, 1.0), (0.0, 0.0), (0.68, 0.0), (0.94, 0.16), (0.94, 0.40), (0.68, 0.54), (0.0, 0.54)),
          ((0.52, 0.54), (0.96, 1.0))],
    "S": [((0.92, 0.16), (0.74, 0.0), (0.24, 0.0), (0.06, 0.16), (0.06, 0.34), (0.24, 0.48), (0.76, 0.54),
           (0.95, 0.68), (0.95, 0.84), (0.74, 1.0), (0.22, 1.0), (0.04, 0.84))],
    "T": [((0.0, 0.0), (1.0, 0.0)), ((0.50, 0.0), (0.50, 1.0))],
    "U": [((0.04, 0.0), (0.04, 0.78), (0.26, 1.0), (0.74, 1.0), (0.96, 0.78), (0.96, 0.0))],
    "V": [((0.0, 0.0), (0.50, 1.0), (1.0, 0.0))],
    "W": [((0.0, 0.0), (0.22, 1.0), (0.50, 0.42), (0.78, 1.0), (1.0, 0.0))],
    "X": [((0.04, 0.0), (0.96, 1.0)), ((0.96, 0.0), (0.04, 1.0))],
    "Y": [((0.02, 0.0), (0.50, 0.50), (0.98, 0.0)), ((0.50, 0.50), (0.50, 1.0))],
    "Z": [((0.04, 0.0), (0.96, 0.0), (0.04, 1.0), (0.96, 1.0))],
    "0": [((0.26, 0.0), (0.74, 0.0), (0.94, 0.22), (0.94, 0.78), (0.74, 1.0), (0.26, 1.0), (0.06, 0.78),
           (0.06, 0.22), (0.26, 0.0)), ((0.22, 0.78), (0.78, 0.22))],
    "1": [((0.22, 0.18), (0.54, 0.0), (0.54, 1.0)), ((0.18, 1.0), (0.88, 1.0))],
    "2": [((0.08, 0.20), (0.28, 0.0), (0.74, 0.0), (0.94, 0.18), (0.94, 0.38), (0.06, 1.0), (0.96, 1.0))],
    "3": [((0.08, 0.14), (0.28, 0.0), (0.74, 0.0), (0.92, 0.16), (0.92, 0.36), (0.70, 0.48), (0.40, 0.48)),
          ((0.70, 0.48), (0.94, 0.62), (0.94, 0.84), (0.74, 1.0), (0.26, 1.0), (0.06, 0.86))],
    "4": [((0.70, 1.0), (0.70, 0.0), (0.04, 0.68), (0.96, 0.68))],
    "5": [((0.90, 0.0), (0.14, 0.0), (0.08, 0.44), (0.70, 0.42), (0.94, 0.60), (0.94, 0.84), (0.74, 1.0),
           (0.26, 1.0), (0.06, 0.86))],
    "6": [((0.86, 0.10), (0.66, 0.0), (0.30, 0.0), (0.06, 0.24), (0.06, 0.80), (0.26, 1.0), (0.74, 1.0),
           (0.94, 0.80), (0.94, 0.62), (0.74, 0.44), (0.26, 0.44), (0.06, 0.62))],
    "7": [((0.04, 0.0), (0.96, 0.0), (0.36, 1.0))],
    "8": [((0.26, 0.48), (0.08, 0.34), (0.08, 0.16), (0.28, 0.0), (0.72, 0.0), (0.92, 0.16), (0.92, 0.34),
           (0.74, 0.48), (0.26, 0.48), (0.06, 0.64), (0.06, 0.84), (0.26, 1.0), (0.74, 1.0), (0.94, 0.84),
           (0.94, 0.64), (0.74, 0.48))],
    "9": [((0.14, 0.90), (0.34, 1.0), (0.70, 1.0), (0.94, 0.76), (0.94, 0.20), (0.74, 0.0), (0.26, 0.0),
           (0.06, 0.20), (0.06, 0.38), (0.26, 0.56), (0.74, 0.56), (0.94, 0.38))],
    "-": [((0.12, 0.52), (0.88, 0.52))],
    "+": [((0.10, 0.52), (0.90, 0.52)), ((0.50, 0.16), (0.50, 0.88))],
    "=": [((0.10, 0.36), (0.90, 0.36)), ((0.10, 0.68), (0.90, 0.68))],
    ".": [((0.46, 0.94), (0.54, 0.94))],
    ":": [((0.48, 0.30), (0.52, 0.30)), ((0.48, 0.76), (0.52, 0.76))],
    "/": [((0.86, 0.0), (0.14, 1.0))],
    " ": [],
}

BG, PANEL = (17, 17, 17), (24, 24, 31)
PURPLE, PURPLE_HI = (54, 0, 108), (91, 25, 166)
YELLOW, WHITE = (255, 255, 0), (255, 255, 255)
MUTED, SUBTLE = (212, 212, 216), (156, 163, 175)
NARROW = "I.: "


def _background():
    """The dark ground with two purple glows, as rows of bytes. Each glow is a product of an x and a y factor."""
    glows = [(PURPLE_HI, 0.45, [math.exp(-((x - 980) / 420) ** 2) for x in range(WIDTH)], 140, 300),
             (PURPLE, 0.55, [math.exp(-((x - 160) / 360) ** 2) for x in range(WIDTH)], 560, 260)]
    rows = []
    for y in range(HEIGHT):
        channels = [[c] * WIDTH for c in BG]
        for color, alpha, across, cy, spread in glows:
            down = alpha * math.exp(-((y - cy) / spread) ** 2)
            channels = [[v + (c - v) * down * a for v, a in zip(ch, across)] for ch, c in zip(channels, color)]
        row = bytearray(3 * WIDTH)
        for i, ch in enumerate(channels):
            row[i::3] = bytes(int(v + 0.5) for v in ch)
        rows.append(row)
    return rows


def _paint(rows, box, coverage, color, alpha):
    """Blend ``color`` into the pixels of ``box`` by ``coverage(x, y)`` (at most 1) times ``alpha``."""
    x0, y0, x1, y1 = box
    for y in range(max(0, math.floor(y0)), min(HEIGHT, math.ceil(y1) + 1)):
        row = rows[y]
        for x in range(max(0, math.floor(x0)), min(WIDTH, math.ceil(x1) + 1)):
            a = coverage(x, y) * alpha
            if a > 0:
                for i in range(3):
                    v = row[3 * x + i]
                    row[3 * x + i] = int(v + (color[i] - v) * a + 0.5)


def _line(rows, x0, y0, x1, y1, radius, color, alpha=1.0):
    """A segment with round ends; one of length zero is a disc."""
    dx, dy = x1 - x0, y1 - y0
    length2 = dx * dx + dy * dy

    def coverage(x, y):
        t = min(1.0, max(0.0, ((x - x0) * dx + (y - y0) * dy) / length2)) if length2 else 0.0
        return min(1.0, (radius + 0.75 - math.hypot(x - x0 - t * dx, y - y0 - t * dy)) / 1.5)

    pad = radius + 1
    _paint(rows, (min(x0, x1) - pad, min(y0, y1) - pad, max(x0, x1) + pad, max(y0, y1) + pad), coverage, color, alpha)


def _disc(rows, x, y, radius, color, alpha=1.0):
    _line(rows, x, y, x, y, radius, color, alpha)


def _box(rows, x, y, w, h, r, fill, fill_alpha, stroke_alpha):
    """A rounded rectangle with a thin white outline."""
    cx, cy = x + w / 2, y + h / 2

    def outside(px, py):
        qx, qy = abs(px - cx) - (w / 2 - r), abs(py - cy) - (h / 2 - r)
        return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r

    area = (x - 2, y - 2, x + w + 2, y + h + 2)
    _paint(rows, area, lambda px, py: min(1.0, (0.75 - outside(px, py)) / 1.5), fill, fill_alpha)
    _paint(rows, area, lambda px, py: min(1.0, (1.5 - abs(outside(px, py))) / 1.5), WHITE, stroke_alpha)


def _advance(ch, char_w):
    return char_w * (0.55 if ch in NARROW else 1.0)


def _text_width(text, char_w, tracking):
    return sum(_advance(ch, char_w) for ch in text) + char_w * tracking * (len(text) - 1)


def _text(rows, text, x, y, char_w, char_h, radius, color, alpha=1.0, tracking=0.34):
    for ch in text.upper():
        if ch not in _GLYPHS:
            raise ValueError(f"og-image: no glyph for {ch!r} in {text!r}; add it to _GLYPHS")
        w = _advance(ch, char_w)
        for stroke in _GLYPHS[ch]:
            for (ax, ay), (bx, by) in zip(stroke, stroke[1:]):
                _line(rows, x + ax * w, y + ay * char_h, x + bx * w, y + by * char_h, radius, color, alpha)
        x += w + char_w * tracking


def _png(rows):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + bytes(r) for r in rows), 9)) + chunk(b"IEND", b""))


def _decoding_graph(rows, x, y):
    """A grid of checks: four detection events (yellow) and the two error chains a decoder pairs them with."""
    step, n = 56, 6
    points = {(i, j): (x + i * step, y + j * step) for i in range(n) for j in range(n)}
    for (i, j), (px, py) in points.items():
        for other in ((i + 1, j), (i, j + 1)):
            if other in points:
                _line(rows, px, py, *points[other], 0.8, WHITE, 0.22)
    chains = (((1, 1), (2, 1), (2, 2), (3, 2)), ((4, 3), (4, 4), (3, 4), (2, 4)))
    for chain in chains:
        for a, b in zip(chain, chain[1:]):
            _line(rows, *points[a], *points[b], 2.6, YELLOW, 0.8)
    events = {end for chain in chains for end in (chain[0], chain[-1])}
    for p, (px, py) in points.items():
        if p in events:
            _disc(rows, px, py, 15, YELLOW, 0.22)
            _disc(rows, px, py, 8, YELLOW)
        else:
            _disc(rows, px, py, 4.5, MUTED)


@functools.lru_cache(maxsize=1)
def og_image_png(site_url):
    """The card as PNG bytes. ``site_url`` is the board's public address, drawn at the bottom."""
    rows = _background()
    _box(rows, 72, 56, 76, 8, 4, YELLOW, 1.0, 0.0)

    # The board's mark: the six-node cycle of site_assets.MARK.
    mx, my = 104, 128
    _box(rows, mx - 38, my - 38, 76, 76, 16, PANEL, 0.95, 0.22)
    ring = [(mx, my - 22), (mx - 20, my - 11), (mx - 20, my + 11), (mx, my + 22), (mx + 20, my + 11), (mx + 20, my - 11)]
    for a, b in zip(ring, ring[1:] + ring[:1]):
        _line(rows, *a, *b, 2.2, WHITE, 0.88)
    for p in ring[1:]:
        _disc(rows, *p, 5.2, WHITE)
    _disc(rows, *ring[0], 6, YELLOW)

    _text(rows, "UNITARY FOUNDATION", 162, 117, 15, 22, 2, YELLOW, 0.95, 0.45)
    _text(rows, "DECODER", 72, 206, 46, 68, 5, WHITE)
    _text(rows, "CHALLENGE", 72, 294, 46, 68, 5, WHITE)
    _text(rows, "BETTER DECODERS FOR", 74, 398, 13.5, 21, 1.7, MUTED, 0.92, 0.36)
    _text(rows, "QUANTUM ERROR CORRECTION", 74, 432, 13.5, 21, 1.7, MUTED, 0.92, 0.36)
    x = 72
    for label in ("OPEN LEADERBOARD", "FRESH SHOTS EVERY RUN"):
        w = _text_width(label, 9.5, 0.32) + 48
        _box(rows, x, 496, w, 48, 24, PANEL, 0.92, 0.18)
        _text(rows, label, x + 24, 513, 9.5, 14.5, 1.35, WHITE, 0.92, 0.32)
        x += w + 16
    _text(rows, site_url.split("://", 1)[-1].rstrip("/"), 74, 578, 8.8, 13, 1.1, SUBTLE, 0.85)

    _box(rows, 758, 92, 376, 456, 22, PANEL, 0.9, 0.16)
    _text(rows, "DETECTION EVENTS", 786, 122, 11, 16, 1.5, YELLOW, 0.95, 0.38)
    _decoding_graph(rows, 806, 200)
    return _png(rows)
