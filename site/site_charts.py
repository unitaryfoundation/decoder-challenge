# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: site/site_charts.py
#   commit: f1db4f9bdf684a7c9e82f06eed2b4baf9b363f89
#   adapted: the reigning record of a task's pooled LFR on a log axis, one chart per regime: the line starts at the
#     initial reigning record and steps only at non-draft significant records, every entry is a dot, and each pinned
#     baseline's LFR is a dashed reference line with labels kept apart; a zero LFR sits on the axis floor; round-rate ticks
#     with a finer fallback and the range's ends labelled when they still give fewer than two; the chart of LFR
#     against decoding time, its Pareto frontier and the interval strips are this board's own
"""Small inline SVG charts: a task's reigning record after each result, LFR against decoding time, and a table row's interval.

The record chart's line starts at the initial reigning record and steps only at a significant
record that is not a draft, so neither a lucky point estimate that did not pass the paired test
nor a draft record, which replaces no leader (RULES.md), moves it; every entry is a dot at its
own pooled LFR. The chart is a view of the same official results as the tables; it ranks nothing.
Every label is escaped, and every coordinate is a number this module formats itself, so nothing
from a result file reaches the SVG unescaped.
"""

import html
import math

WIDTH, HEIGHT = 640, 240
PAD_L, PAD_R, PAD_T, PAD_B = 58, 120, 14, 30


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _rate(v):
    return "0" if v == 0 else f"{100 * v:.3g}%"


LABEL_GAP = 12  # px between two baseline labels
FINE = (1, 1.5, 2, 3, 5, 7)


def _round_ticks(lo, hi, mults):
    return [float(f"{m * 10.0 ** k:.3g}") for k in range(math.floor(lo), math.ceil(hi) + 1) for m in mults
            if lo <= math.log10(m * 10.0 ** k) <= hi]


def _edge(v, inward):
    """v rounded to two significant digits, up (inward=1) or down (inward=-1), so it stays inside the range."""
    scale = 10.0 ** (math.floor(math.log10(v)) - 1)
    return float(f"{(math.ceil(v / scale - 1e-9) if inward > 0 else math.floor(v / scale + 1e-9)) * scale:.3g}")


def _ticks(lo, hi):
    """Rates inside [10^lo, 10^hi] to label the log axis: at least two, at most about six.

    Round rates first (1, 2 and 5 times a power of ten, thinned when there are too many). A narrow
    range falls back to 1, 1.5, 2, 3, 5 and 7 per decade, and if that still gives fewer than two,
    the bottom and top of the range are labelled too, unless a round tick already sits near them.
    """
    for mults in ((1, 2, 5), (1, 3), (1,)):
        ticks = _round_ticks(lo, hi, mults)
        if len(ticks) <= 6:
            break
    else:
        step = math.ceil((hi - lo) / 6)
        ticks = [10.0 ** k for k in range(math.ceil(lo), math.floor(hi) + 1, step)]
    if len(ticks) < 2:
        ticks = _round_ticks(lo, hi, FINE)
    if len(ticks) < 2:
        near = 0.1 * (hi - lo)
        for e in (_edge(10.0 ** lo, 1), _edge(10.0 ** hi, -1)):
            if all(abs(math.log10(e) - math.log10(t)) > near for t in ticks):
                ticks.append(e)
    return sorted(ticks)


def _label_ys(ys, gap=LABEL_GAP):
    """Label positions for lines at heights `ys`, in the same order, each at least `gap` below the one above."""
    out, last = {}, None
    for i in sorted(range(len(ys)), key=lambda i: ys[i]):
        y = ys[i] if last is None else max(ys[i], last + gap)
        out[i] = last = y
    return [out[i] for i in range(len(ys))]


def _open_svg(label):
    return [f'<svg class=chart viewBox="0 0 {WIDTH} {HEIGHT}" role=img aria-label="{html.escape(label)}">',
            f"<title>{html.escape(label)}</title>"]


def _lfr_axis(values, w):
    """The log LFR axis for a plot `w` wide: (the height of a rate, the axis and grid lines with their labels)."""
    h = HEIGHT - PAD_T - PAD_B
    positive = [v for v in values if v > 0]
    # A zero LFR (no failure in the shots) has no logarithm: it sits on the axis floor, half the smallest rate.
    floor = (min(positive) / 2 if min(values) == 0 else min(positive)) if positive else 1e-4
    lo, hi = math.log10(floor), math.log10(max(positive)) if positive else math.log10(floor) + 1
    pad = max((hi - lo) * 0.08, 0.15)
    lo, hi = lo - pad, hi + pad

    def sy(v):
        y = math.log10(v if v > 0 else floor)  # a tick can be under the lowest rate, so only zero is floored
        return PAD_T + h * (hi - y) / (hi - lo)

    out = [f"<line class=ax x1={PAD_L} y1={PAD_T + h} x2={PAD_L + w} y2={PAD_T + h} />",
           f"<line class=ax x1={PAD_L} y1={PAD_T} x2={PAD_L} y2={PAD_T + h} />"]
    zero = min(values) == 0
    ticks = [(t, _rate(t)) for t in _ticks(lo, hi) if not zero or t > floor * 1.5]
    for tick, text in ticks + ([(floor, "0")] if zero else []):
        y = sy(tick)
        out.append(f"<line class=grid x1={PAD_L} y1={y:.1f} x2={PAD_L + w} y2={y:.1f} />"
                   f"<text x={PAD_L - 6} y={y + 4:.1f} text-anchor=end>{text}</text>")
    return sy, out


def running_best_svg(points, baselines, label, start=None):
    """An SVG of the reigning record, or "" when there is no point to draw.

    `points` lists (submission id, pooled LFR, significant record, draft) in
    the order the results reached main; `baselines` lists (method name, pooled
    LFR) drawn as dashed reference lines. `start` is the pooled LFR of the
    initial reigning record, or None when it is unknown. The record line starts
    there (or, with None, at the first record) and steps to a significant
    record's LFR at that record, unless it is a draft, and nowhere else; every
    point is a dot, and only those the line steps to are highlighted. `label`
    names the chart for screen readers.
    """
    points = [(str(s), float(v), bool(sig), bool(draft)) for s, v, sig, draft in points if _finite(v)]
    baselines = [(str(n), float(v)) for n, v in baselines if _finite(v)]
    if not points:
        return ""
    record = float(start) if _finite(start) else None
    w = WIDTH - PAD_L - PAD_R
    n = len(points)

    def sx(i):
        return PAD_L + w * i / n

    sy, axis = _lfr_axis([v for _, v, _, _ in points] + [v for _, v in baselines]
                         + ([] if record is None else [record]), w)
    out = _open_svg(label) + axis
    out.append(f"<text x={PAD_L} y={HEIGHT - 8}>{'baselines' if baselines else 'start'}</text>"
               f"<text x={PAD_L + w} y={HEIGHT - 8} text-anchor=end>result {n}</text>")
    ordered = sorted(baselines, key=lambda b: b[1])
    for (name, v), ly in zip(ordered, _label_ys([sy(v) for _, v in ordered])):
        y = sy(v)
        out.append(f"<line class=base x1={PAD_L} y1={y:.1f} x2={PAD_L + w} y2={y:.1f}>"
                   f"<title>{html.escape(name)}: LFR {_rate(v)}</title></line>"
                   f"<text class=basel x={PAD_L + w + 6} y={ly + 4:.1f}>{html.escape(name[:18])}</text>")
    path = [] if record is None else [f"M{sx(0):.1f},{sy(record):.1f}"]
    for i, (_, v, sig, draft) in enumerate(points, start=1):
        if not sig or draft:
            continue
        if record is None:
            path.append(f"M{sx(i):.1f},{sy(v):.1f}")
        else:
            path.append(f"L{sx(i):.1f},{sy(record):.1f} L{sx(i):.1f},{sy(v):.1f}")
        record = v
    if path:
        path.append(f"L{sx(n):.1f},{sy(record):.1f}")
        out.append(f'<path class=run d="{" ".join(path)}" />')
    for i, (sid, v, sig, draft) in enumerate(points, start=1):
        what = (" &middot; significant record" + (" (draft)" if draft else "")) if sig else ""
        moved = sig and not draft
        out.append(f'<circle class="pt{" sig" if moved else ""}" cx={sx(i):.1f} cy={sy(v):.1f} r={6 if moved else 4}>'
                   f"<title>{html.escape(sid)}: LFR {_rate(v)}{what}</title></circle>")
    out.append("</svg>")
    return "".join(out)


def interval_scale(intervals):
    """(lo, hi) of the log axis that a table's interval strips share, from (low, high) rates, or None with no rate."""
    rates = [v for pair in intervals for v in pair if _finite(v) and v > 0]
    if not rates:
        return None
    lo, hi = math.log10(min(rates)), math.log10(max(rates))
    pad = max((hi - lo) * 0.06, 0.03)
    return lo - pad, hi + pad


def interval_strip(rate, interval, band, scale, label):
    """One table row's 95% interval as a line with a dot at its rate, over the reigning record's interval as a band.

    The strip fills its cell, so the bands of neighbouring rows join into one. All lengths are percentages of the
    cell. A rate of zero, which has no logarithm, sits at the left edge. ``band`` is None when no record is known."""
    lo, hi = scale

    def x(v):
        return 0.0 if v <= 0 else min(100.0, max(0.0, 100 * (math.log10(v) - lo) / (hi - lo)))

    a, b = (x(v) for v in interval)
    shade = ""
    if band:
        c, d = (x(v) for v in band)
        shade = f"<rect class=band x={c:.1f}% y=0 width={max(d - c, 0.5):.1f}% height=100% />"
    return (f'<svg class=strip role=img aria-label="{html.escape(label)}">{shade}'
            f"<line class=ci x1={a:.1f}% y1=50% x2={b:.1f}% y2=50% />"
            f"<circle class=pt cx={x(rate):.1f}% cy=50% r=3.5 /></svg>")


TIME_PAD_R = 24
MAX_LABELS = 8
CHAR_W = 6.5  # px, a generous width for one character of a dot's name


def pareto_frontier(points):
    """The points that no other one matches or beats on both time and LFR, from fastest to slowest.

    `points` are those of `time_svg`. Of several points with the same time and LFR, the first is kept."""
    front = []
    for p in sorted(points, key=lambda p: p[2:]):
        if not front or p[3] < front[-1][3]:
            front.append(p)
    return front


def time_svg(points, label, cap=None):
    """An SVG of pooled LFR against decoding time, or "" when there is no point to draw.

    `points` lists (name, kind, time as a multiple of serial BP+LSD-0, pooled LFR); `kind` is "baseline",
    "general" or "instance_specific" and sets the dot's style. Both axes are logarithmic, and the time
    axis always shows 1 and, when it is given, the time cap `cap`. Every dot has its figures as a tooltip.
    Up to MAX_LABELS dots are all named; above that, only those that no other dot beats on both time and
    LFR. With two dots or more, a stepped line through `pareto_frontier` marks the edge of the area where
    some dot is at least as fast and fails at most as often.
    """
    points = [(str(s), kind, float(m), float(v)) for s, kind, m, v in points if _finite(v) and _finite(m) and m > 0]
    if not points:
        return ""
    w = WIDTH - PAD_L - TIME_PAD_R
    lo = math.log10(min(1, *(m for _, _, m, _ in points))) - 0.12
    hi = math.log10(max(cap or 1, *(m for _, _, m, _ in points))) + 0.04

    def sx(m):
        return PAD_L + w * (math.log10(m) - lo) / (hi - lo)

    sy, axis = _lfr_axis([v for _, _, _, v in points], w)
    bottom = HEIGHT - PAD_B
    out = _open_svg(label) + axis
    for m in _ticks(lo, hi):
        out.append(f"<text x={sx(m):.1f} y={HEIGHT - 12} text-anchor=middle>{m:g}&times;</text>")
    # The name of the line at 1 goes on its left where it fits there, clear of the cap's.
    beside = (-5, "end") if sx(1) - PAD_L > CHAR_W * len("serial BP+LSD-0") + 5 else (5, "start")
    for m, text, (gap, anchor) in ((1, "serial BP+LSD-0", beside), *([(cap, "time cap", (-5, "end"))] if cap else [])):
        out.append(f"<line class=base x1={sx(m):.1f} y1={PAD_T} x2={sx(m):.1f} y2={bottom} />"
                   f"<text class=basel x={sx(m) + gap:.1f} y={PAD_T + 8} text-anchor={anchor}>{text}</text>")
    if len(points) > 1:
        front = pareto_frontier(points)
        steps = "".join(f" H{sx(m):.1f} V{sy(v):.1f}" for _, _, m, v in front)
        out.append(f'<path class=front d="M{sx(front[0][2]):.1f},{PAD_T}{steps} H{PAD_L + w}" />')
    for name, kind, m, v in points:
        out.append(f'<circle class="pt {kind}" cx={sx(m):.1f} cy={sy(v):.1f} r=4.5>'
                   f"<title>{html.escape(name)}: LFR {_rate(v)}, {m:.3g}&times; serial BP+LSD-0</title></circle>")
    named = points if len(points) <= MAX_LABELS else [
        p for p in points if not any(q[2] <= p[2] and q[3] <= p[3] and q[2:] != p[2:] for q in points)]
    placed = []  # (left, right, height) of each name so far; one that would overlap another moves down
    for name, _, m, v in sorted(named, key=lambda p: -p[3]):
        name, y = name[:28], sy(v)
        width = CHAR_W * len(name)
        left = sx(m) + 9 + width > WIDTH
        x0 = sx(m) - 9 - width if left else sx(m) + 9
        for a, b, other in sorted(placed, key=lambda p: p[2]):
            if a < x0 + width and x0 < b and abs(y - other) < LABEL_GAP:
                y = other + LABEL_GAP
        placed.append((x0, x0 + width, y))
        out.append(f"<text x={sx(m) + (-9 if left else 9):.1f} y={y + 4:.1f}{' text-anchor=end' if left else ''}>"
                   f"{html.escape(name)}</text>")
    out.append("</svg>")
    return "".join(out)
