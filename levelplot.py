"""
Level graph: momentary loudness of the original episode (blue), the original
after ducking (red) and the AD at its mixing level (green), with the AD lines,
the AD level and the background limit under AD marked.
Writes a self-contained SVG (no plotting libraries needed).
"""

W, H = 1040, 420
L, R, T, B = 76, 36, 30, 104          # plot margins (white border; key at bottom)
Y_MIN = -60.0


def _bucket_max(grid, n_buckets):
    """Downsample a 10 Hz loudness grid to n_buckets points (max per bucket).
    None values (silent AD) are skipped; an all-None bucket stays None."""
    if not grid:
        return []
    size = max(1, len(grid) / n_buckets)
    out, i = [], 0.0
    while int(i) < len(grid):
        chunk = [v for v in grid[int(i): max(int(i) + 1, int(i + size))] if v is not None]
        out.append(max(chunk) if chunk else None)
        i += size
    return out


def _fmt_time(sec):
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def write_svg(path, duration, orig_grid, ducked_grid, ad_grid, ad_level, duck_threshold, speech):
    """ad_grid may contain None where the AD is silent."""
    pw, ph = W - L - R, H - T - B
    peak = max([v for v in orig_grid if v > -70] + [v for v in ad_grid if v is not None] + [-30.0])
    top_db = max(peak + 3, -10.0)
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
        d, pen = [], False
        for i, v in enumerate(pts):
            if v is None:
                pen = False
                continue
            d.append(f"{'L' if pen else 'M'}{x((i + 0.5) * step):.1f},{y(v):.1f}")
            pen = True
        return " ".join(d)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
             f'font-family="-apple-system,Segoe UI,Roboto,sans-serif" font-size="11">',
             f'<rect x="0" y="0" width="{W}" height="{H}" fill="#ffffff"/>']

    # AD lines
    for s, e in speech:
        parts.append(f'<rect x="{x(s):.1f}" y="{T}" width="{max(0.8, x(e) - x(s)):.1f}" '
                     f'height="{ph}" fill="#7c3aed" opacity="0.12"/>')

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
    parts.append(f'<text x="22" y="{T + ph / 2:.0f}" fill="#6b7385" '
                 f'transform="rotate(-90 22 {T + ph / 2:.0f})" text-anchor="middle">LUFS (momentary)</text>')

    # Reference lines
    refs = ((ad_level, "#15803d", "2 3", f"AD level = episode median {ad_level:.1f} LUFS"),
            (duck_threshold, "#0f172a", "8 4", f"Background limit under AD {duck_threshold:.1f} LUFS"))
    for val, colour, dash, _ in refs:
        parts.append(f'<line x1="{L}" x2="{W - R}" y1="{y(val):.1f}" y2="{y(val):.1f}" '
                     f'stroke="{colour}" stroke-width="1.4" stroke-dasharray="{dash}"/>')

    # Curves: original blue, original after ducking red, AD green
    parts.append(f'<path d="{line_path(ducked_grid)}" fill="none" stroke="#dc2626" stroke-width="1.6"/>')
    parts.append(f'<path d="{line_path(orig_grid)}" fill="none" stroke="#2563eb" stroke-width="1.1"/>')
    parts.append(f'<path d="{line_path(ad_grid)}" fill="none" stroke="#16a34a" stroke-width="1.3"/>')

    # Key, below the graph in two rows
    items = [("#2563eb", "Original episode", "line", None),
             ("#dc2626", "Original after ducking", "line", None),
             ("#16a34a", "AD (at mixing level)", "line", None),
             ("#7c3aed", "AD playing", "box", None)] + \
            [(c, lbl, "ref", d) for _, c, d, lbl in refs]
    kx, ky = L, H - B + 50
    for n, (colour, label, kind, dash) in enumerate(items):
        if n == 4:
            kx, ky = L, ky + 24
        if kind == "box":
            parts.append(f'<rect x="{kx}" y="{ky - 9}" width="24" height="12" fill="{colour}" opacity="0.18" '
                         f'stroke="{colour}" stroke-opacity="0.5"/>')
        else:
            extra = f' stroke-dasharray="{dash}"' if dash else ""
            parts.append(f'<line x1="{kx}" x2="{kx + 24}" y1="{ky - 3}" y2="{ky - 3}" stroke="{colour}" '
                         f'stroke-width="2.5"{extra}/>')
        parts.append(f'<text x="{kx + 32}" y="{ky + 1}" fill="#1d2330" font-size="12">{label}</text>')
        kx += 32 + 7 * len(label) + 36

    parts.append(f'<rect x="{L}" y="{T}" width="{pw}" height="{ph}" fill="none" stroke="#d5d9e2"/>')
    parts.append("</svg>")
    with open(path, "w") as f:
        f.write("\n".join(parts))
