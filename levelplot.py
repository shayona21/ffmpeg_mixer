"""
Level graph: momentary loudness of the original vs the final mix over time,
with the ceiling, the median (AD target) and the AD lines marked.
Writes a self-contained SVG (no plotting libraries needed).
"""

W, H = 1000, 340
L, R, T, B = 56, 16, 34, 44           # plot margins
Y_MIN = -60.0


def _bucket_max(grid, n_buckets):
    """Downsample a 10 Hz loudness grid to n_buckets points (max per bucket)."""
    if not grid:
        return []
    size = max(1, len(grid) / n_buckets)
    out, i = [], 0.0
    while int(i) < len(grid):
        chunk = grid[int(i): max(int(i) + 1, int(i + size))]
        out.append(max(chunk))
        i += size
    return out


def _fmt_time(sec):
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def write_svg(path, duration, orig_grid, final_grid, ceiling, max_level, median, speech):
    pw, ph = W - L - R, H - T - B
    top_db = max(max_level + 3, ceiling + 6, -10.0)
    top_db = float(int(top_db / 5 + (1 if top_db > 0 else 0)) * 5)

    def x(t):
        return L + pw * (t / duration if duration else 0)

    def y(db):
        db = max(Y_MIN, min(top_db, db))
        return T + ph * (top_db - db) / (top_db - Y_MIN)

    def line_path(grid):
        pts = _bucket_max(grid, pw)
        if not pts:
            return ""
        step = duration / len(pts)
        return "M" + " L".join(f"{x((i + 0.5) * step):.1f},{y(v):.1f}" for i, v in enumerate(pts))

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
             f'font-family="-apple-system,Segoe UI,Roboto,sans-serif" font-size="11">',
             f'<rect x="0" y="0" width="{W}" height="{H}" fill="#ffffff"/>']

    # AD lines
    for s, e in speech:
        parts.append(f'<rect x="{x(s):.1f}" y="{T}" width="{max(0.8, x(e) - x(s)):.1f}" '
                     f'height="{ph}" fill="#7F77DD" opacity="0.13"/>')

    # Grid + axis labels
    db = top_db
    while db >= Y_MIN:
        parts.append(f'<line x1="{L}" x2="{W - R}" y1="{y(db):.1f}" y2="{y(db):.1f}" '
                     f'stroke="#e6e8ee" stroke-width="1"/>')
        parts.append(f'<text x="{L - 6}" y="{y(db) + 4:.1f}" text-anchor="end" fill="#6b7385">{db:.0f}</text>')
        db -= 10
    n_ticks = 8
    for k in range(n_ticks + 1):
        t = duration * k / n_ticks
        parts.append(f'<text x="{x(t):.1f}" y="{H - B + 16}" text-anchor="middle" fill="#6b7385">{_fmt_time(t)}</text>')
    parts.append(f'<text x="14" y="{T + ph / 2:.0f}" fill="#6b7385" '
                 f'transform="rotate(-90 14 {T + ph / 2:.0f})" text-anchor="middle">LUFS (momentary)</text>')

    # Reference lines
    for val, colour, dash, label in (
            (max_level, "#9aa0ad", "2 3", f"max level (P95) {max_level:.1f}"),
            (ceiling, "#1D9E75", "6 4", f"ceiling {ceiling:.1f}"),
            (median, "#534AB7", "2 3", f"median / AD target {median:.1f}")):
        parts.append(f'<line x1="{L}" x2="{W - R}" y1="{y(val):.1f}" y2="{y(val):.1f}" '
                     f'stroke="{colour}" stroke-width="1.2" stroke-dasharray="{dash}"/>')
        parts.append(f'<text x="{W - R - 4}" y="{y(val) - 4:.1f}" text-anchor="end" fill="{colour}">{label}</text>')

    # Curves
    parts.append(f'<path d="{line_path(orig_grid)}" fill="none" stroke="#9aa0ad" stroke-width="1"/>')
    parts.append(f'<path d="{line_path(final_grid)}" fill="none" stroke="#0F6E56" stroke-width="1.2" opacity="0.9"/>')

    # Legend
    lx = L
    for colour, label, kind in (("#9aa0ad", "Original episode", "line"),
                                ("#0F6E56", "Final mix", "line"),
                                ("#7F77DD", "AD playing", "box")):
        if kind == "line":
            parts.append(f'<line x1="{lx}" x2="{lx + 22}" y1="16" y2="16" stroke="{colour}" stroke-width="2"/>')
        else:
            parts.append(f'<rect x="{lx}" y="10" width="22" height="12" fill="{colour}" opacity="0.25"/>')
        parts.append(f'<text x="{lx + 28}" y="20" fill="#1d2330">{label}</text>')
        lx += 28 + 7 * len(label) + 24

    parts.append(f'<rect x="{L}" y="{T}" width="{pw}" height="{ph}" fill="none" stroke="#d5d9e2"/>')
    parts.append("</svg>")
    with open(path, "w") as f:
        f.write("\n".join(parts))
