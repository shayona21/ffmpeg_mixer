"""
Level statistics and the ceiling-ducking gain curve.

Works on the ebur128 momentary-loudness series (one value every 100 ms).
Pure Python, no audio I/O.
"""

import math

FRAME_S = 0.1            # ebur128 reports every 100 ms
MOMENTARY_WINDOW_S = 0.4


def centred_grid(times, values, duration):
    """
    Resample a loudness series onto a uniform 100 ms grid starting at t = 0,
    with each value placed at the CENTRE of its measurement window
    (ebur128 timestamps the window's end). Missing ends are held flat.
    """
    shift = MOMENTARY_WINDOW_S / 2.0
    pts = [(t - shift, v) for t, v in zip(times, values)]
    n = int(math.ceil(duration / FRAME_S)) + 1
    grid, j = [], 0
    for k in range(n):
        tk = k * FRAME_S
        while j + 1 < len(pts) and pts[j + 1][0] <= tk:
            j += 1
        if not pts:
            grid.append(-120.0)
        elif tk <= pts[0][0]:
            grid.append(pts[0][1])
        elif j + 1 >= len(pts):
            grid.append(pts[-1][1])
        else:
            (t0, v0), (t1, v1) = pts[j], pts[j + 1]
            a = (tk - t0) / (t1 - t0) if t1 > t0 else 0.0
            grid.append(v0 + a * (v1 - v0))
    return grid


def percentile(values, p):
    """Linear-interpolated percentile (p in 0..100) of a non-empty list."""
    v = sorted(values)
    if not v:
        raise ValueError("no values")
    pos = (len(v) - 1) * p / 100.0
    lo, hi = int(math.floor(pos)), int(math.ceil(pos))
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def episode_stats(momentary, gate_lufs, ceiling_pct, ceiling_below_db):
    """Ceiling and median of the episode's (gated) momentary loudness."""
    active = [m for m in momentary if m > gate_lufs]
    if not active:
        return None
    max_level = percentile(active, ceiling_pct)
    return {
        "max_level": max_level,                       # e.g. 95th percentile
        "ceiling": max_level - ceiling_below_db,
        "median": percentile(active, 50),
        "active_fraction": len(active) / len(momentary),
    }


def ceiling_gain_db(grid, ceiling, gate_lufs, max_reduction_db, lookahead_s, smooth_s,
                    min_duck_db=0.0):
    """
    Gain (dB, <= 0) for the original while AD plays. Each moment louder than
    the ceiling is brought down to it; every moment also gets at least
    min_duck_db of reduction, so there is always an audible dip under the AD.
    Never more than max_reduction_db.

    Shaped so it sounds seamless and still reaches full depth:
      1. hold: rolling minimum over +/- (lookahead + half the smoothing window),
         so the reduction is in place before a loud moment starts (offline,
         so we can look ahead) and survives step 2 at full depth;
      2. smoothing: moving average, so the gain glides instead of stepping.
    """
    raw = []
    for m in grid:
        g = -min_duck_db if m <= gate_lufs else min(-min_duck_db, ceiling - m)
        raw.append(max(-max_reduction_db, g))

    n = len(raw)
    sm = max(1, int(round(smooth_s / FRAME_S)))
    half = sm // 2
    hold = max(0, int(round(lookahead_s / FRAME_S))) + half
    if hold:
        held = [min(raw[max(0, i - hold): i + hold + 1]) for i in range(n)]
    else:
        held = raw

    prefix = [0.0]
    for g in held:
        prefix.append(prefix[-1] + g)
    out = []
    for i in range(n):
        a, b = max(0, i - half), min(n, i + half + 1)
        out.append((prefix[b] - prefix[a]) / (b - a))
    return out
