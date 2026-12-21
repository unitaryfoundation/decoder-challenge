# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: site/site_charts.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: the running best of a task's pooled LFR on a log axis, one chart per regime, with each pinned baseline's LFR as a dashed reference line; a zero LFR sits on the axis floor; round-rate ticks
"""Running-best chart: a task's best pooled LFR after each result reached main, as a small inline SVG.

The chart is a view of the same official results as the tables; it ranks
nothing. Every label is escaped, and every coordinate is a number this module
formats itself, so nothing from a result file reaches the SVG unescaped.
"""

import html
import math

WIDTH, HEIGHT = 640, 240
PAD_L, PAD_R, PAD_T, PAD_B = 58, 120, 14, 30


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _rate(v):
    return "0" if v == 0 else f"{v:.3g}"


def _ticks(lo, hi):
    """Round rates (1, 2 and 5 times a power of ten) inside [10^lo, 10^hi], at most about six of them."""
    for mults in ((1, 2, 5), (1, 3), (1,)):
        ticks = [m * 10.0 ** k for k in range(math.floor(lo), math.ceil(hi) + 1) for m in mults
                 if lo <= math.log10(m * 10.0 ** k) <= hi]
        if len(ticks) <= 6:
            return ticks
    step = math.ceil((hi - lo) / 6)
    return [10.0 ** k for k in range(math.ceil(lo), math.floor(hi) + 1, step)]


def running_best_svg(points, baselines, label):
    """An SVG of the running best LFR, or "" when there is no point to draw.

    `points` lists (submission id, pooled LFR, significant record, draft) in
    the order the results reached main; `baselines` lists (method name, pooled
    LFR) drawn as reference lines, the line starting from the best of them.
    `label` names the chart for screen readers.
    """
    points = [(str(s), float(v), bool(sig), bool(draft)) for s, v, sig, draft in points if _finite(v)]
    baselines = [(str(n), float(v)) for n, v in baselines if _finite(v)]
    if not points:
        return ""
    values = [v for _, v, _, _ in points] + [v for _, v in baselines]
    positive = [v for v in values if v > 0]
    # A zero LFR (no failure in the shots) has no logarithm: it sits on the axis floor, half the smallest rate.
    floor = (min(positive) / 2 if min(values) == 0 else min(positive)) if positive else 1e-4
    lo, hi = math.log10(floor), math.log10(max(positive)) if positive else math.log10(floor) + 1
    pad = max((hi - lo) * 0.08, 0.15)
    lo, hi = lo - pad, hi + pad
    w, h = WIDTH - PAD_L - PAD_R, HEIGHT - PAD_T - PAD_B
    n = len(points)

    def sx(i):
        return PAD_L + w * i / n

    def sy(v):
        y = math.log10(max(v, floor))
        return PAD_T + h * (hi - y) / (hi - lo)

    out = [f'<svg class=chart viewBox="0 0 {WIDTH} {HEIGHT}" role=img aria-label="{html.escape(label)}">',
           f"<title>{html.escape(label)}</title>",
           f"<line class=ax x1={PAD_L} y1={PAD_T + h} x2={PAD_L + w} y2={PAD_T + h} />",
           f"<line class=ax x1={PAD_L} y1={PAD_T} x2={PAD_L} y2={PAD_T + h} />"]
    zero = min(values) == 0
    ticks = [(t, f"{t:g}") for t in _ticks(lo, hi) if not zero or t > floor * 1.5]
    for tick, text in ticks + ([(floor, "0")] if zero else []):
        y = sy(tick)
        out.append(f"<line class=grid x1={PAD_L} y1={y:.1f} x2={PAD_L + w} y2={y:.1f} />"
                   f"<text x={PAD_L - 6} y={y + 4:.1f} text-anchor=end>{text}</text>")
    out.append(f"<text x={PAD_L} y={HEIGHT - 8}>{'baselines' if baselines else 'start'}</text>"
               f"<text x={PAD_L + w} y={HEIGHT - 8} text-anchor=end>result {n}</text>")
    for name, v in sorted(baselines, key=lambda b: b[1]):
        y = sy(v)
        out.append(f"<line class=base x1={PAD_L} y1={y:.1f} x2={PAD_L + w} y2={y:.1f}>"
                   f"<title>{html.escape(name)}: LFR {_rate(v)}</title></line>"
                   f"<text class=basel x={PAD_L + w + 6} y={y + 4:.1f}>{html.escape(name[:18])}</text>")
    best = min((v for _, v in baselines), default=None)
    path = []
    if best is not None:
        path.append(f"M{sx(0):.1f},{sy(best):.1f}")
    for i, (_, v, _, _) in enumerate(points, start=1):
        if best is None:
            best = v
            path.append(f"M{sx(i):.1f},{sy(v):.1f}")
            continue
        path.append(f"L{sx(i):.1f},{sy(best):.1f}")
        best = min(best, v)
        path.append(f"L{sx(i):.1f},{sy(best):.1f}")
    if len(path) > 1:
        out.append(f'<path class=run d="{" ".join(path)}" />')
    for i, (sid, v, sig, draft) in enumerate(points, start=1):
        what = (" &middot; significant record" + (" (draft)" if draft else "")) if sig else ""
        out.append(f'<circle class="pt{" sig" if sig else ""}" cx={sx(i):.1f} cy={sy(v):.1f} r={6 if sig else 4}>'
                   f"<title>{html.escape(sid)}: LFR {_rate(v)}{what}</title></circle>")
    out.append("</svg>")
    return "".join(out)
