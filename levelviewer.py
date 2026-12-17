"""
Interactive level graph: a self-contained HTML page (no external libraries)
showing momentary loudness of the original episode (blue), the original after
ducking (red) and the AD track at its mixing level (green), with the AD lines,
the AD level and the background limit under AD marked.

Zoom (15 s ... full episode), scroll left/right, overview strip to jump,
prev/next AD buttons, and hover read-outs.
"""

import json


def _r(grid):
    return [round(max(-70.0, v), 1) for v in grid]


def _r_gated(grid):
    """AD curve: None where the AD is silent, so the line breaks between lines."""
    return [round(v, 1) if v is not None else None for v in grid]


def write_html(path, title, duration, orig_grid, ducked_grid, ad_grid, ad_level, duck_threshold,
               speech, step_s=0.1):
    data = {
        "title": title,
        "duration": round(duration, 3),
        "step": step_s,
        "orig": _r(orig_grid),
        "ducked": _r(ducked_grid),
        "ad": _r_gated(ad_grid),
        "ad_level": round(ad_level, 1),
        "threshold": round(duck_threshold, 1),
        "speech": [[round(s, 2), round(e, 2)] for s, e in speech],
    }
    html = (_TEMPLATE
            .replace("__TITLE__", title.replace("<", "").replace("&", "and"))
            .replace("__DATA__", json.dumps(data, separators=(",", ":"))))
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)


_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Levels: __TITLE__</title>
<style>
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
         background: #fff; color: #1d2330; }
  .wrap { padding: 18px 22px 20px; }
  .bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 10px; font-size: 13px; }
  .bar .lbl { color: #6b7385; margin-right: 2px; }
  .bar button { border: 1px solid #d5d9e2; background: #fff; border-radius: 6px; padding: 5px 10px;
                font-size: 12px; cursor: pointer; color: #1d2330; }
  .bar button:hover { border-color: #9aa0ad; }
  .bar button.on { background: #1d2330; color: #fff; border-color: #1d2330; }
  .bar .sep { width: 1px; height: 20px; background: #e3e6ec; margin: 0 6px; }
  .bar .pos { margin-left: auto; color: #6b7385; font-variant-numeric: tabular-nums; }
  #overview { width: 100%; height: 38px; display: block; cursor: pointer; border: 1px solid #e3e6ec;
              border-radius: 6px; margin-bottom: 8px; }
  .scroller { overflow-x: auto; overflow-y: hidden; border: 1px solid #e3e6ec; border-radius: 8px; }
  .spacer { height: 330px; }
  #plot { position: sticky; left: 0; display: block; height: 330px; cursor: crosshair; }
  .legend { display: flex; flex-wrap: wrap; gap: 8px 20px; margin-top: 14px; padding: 10px 12px;
            border: 1px solid #eef0f4; border-radius: 8px; font-size: 12px; }
  .legend span, .legend label { display: inline-flex; align-items: center; gap: 7px; }
  .legend label { cursor: pointer; }
  .legend input { margin: 0; }
  .sw { width: 24px; height: 0; border-top: 2.5px solid; }
  .sw.dash { border-top-style: dashed; border-top-width: 2px; }
  .sw.dot { border-top-style: dotted; border-top-width: 2px; }
  .adbox { width: 18px; height: 12px; background: rgba(124,58,237,.14); border: 1px solid rgba(124,58,237,.4); }
  .hint { font-size: 11px; color: #6b7385; margin-top: 8px; }
</style></head>
<body><div class="wrap">
  <div class="bar" id="bar">
    <span class="lbl">Zoom</span>
    <span id="zooms"></span>
    <span class="sep"></span>
    <button id="prev">&#9664; Prev AD</button>
    <button id="next">Next AD &#9654;</button>
    <span class="pos" id="pos"></span>
  </div>
  <canvas id="overview"></canvas>
  <div class="scroller" id="sc"><div class="spacer" id="sp"><canvas id="plot"></canvas></div></div>
  <div class="legend" id="legend"></div>
  <div class="hint">Scroll sideways with a trackpad, Shift + mouse wheel or the scrollbar. Click or drag
    the overview strip to jump. Hover the graph for exact values.</div>
</div>
<script>
const D = __DATA__;
const C = { orig: '#2563eb', ducked: '#dc2626', adv: '#16a34a', ad: 'rgba(124,58,237,0.10)',
            adEdge: 'rgba(124,58,237,0.45)', lvl: '#15803d', thr: '#0f172a',
            grid: '#eef0f4', axis: '#6b7385' };
const SHOW = { orig: true, ducked: true, adv: true };
const PEAK = Math.max(...D.orig.filter(v => v > -70), ...D.ad.filter(v => v !== null), -30);
const ML = 52, MR = 18, MT = 14, MB = 30, H = 330, YMIN = -60;
const YTOP = Math.ceil(Math.max(PEAK + 3, -10) / 5) * 5;
const N = D.orig.length, DUR = D.duration, STEP = D.step;
const ZOOMS = [[15, '15 s'], [30, '30 s'], [60, '1 min'], [120, '2 min'], [300, '5 min'], [0, 'Full']];
const sc = document.getElementById('sc'), sp = document.getElementById('sp');
const cv = document.getElementById('plot'), ctx = cv.getContext('2d');
const ov = document.getElementById('overview'), octx = ov.getContext('2d');
const dpr = window.devicePixelRatio || 1;
let win = Math.min(60, DUR), pps = 1, plotW = 1, mouseX = null, pending = false;

function fmt(t, dec) {
  t = Math.max(0, t);
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t - h * 3600 - m * 60;
  const ss = dec ? s.toFixed(1).padStart(4, '0') : String(Math.floor(s)).padStart(2, '0');
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + ss;
}
const t0 = () => sc.scrollLeft / pps;
const X = t => ML + (t - t0()) * pps;
const Y = v => MT + (YTOP - Math.max(YMIN, Math.min(YTOP, v))) / (YTOP - YMIN) * (H - MT - MB);

function layout(keepCentre) {
  const centre = keepCentre !== undefined ? keepCentre : t0() + win / 2;
  const w = sc.clientWidth;
  cv.width = w * dpr; cv.height = H * dpr; cv.style.width = w + 'px';
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  plotW = w - ML - MR;
  pps = plotW / win;
  sp.style.width = (w + Math.max(0, DUR - win) * pps) + 'px';
  sc.scrollLeft = Math.max(0, (centre - win / 2) * pps);
  ov.width = ov.clientWidth * dpr; ov.height = ov.clientHeight * dpr;
  octx.setTransform(dpr, 0, 0, dpr, 0, 0);
  document.querySelectorAll('#zooms button').forEach(b =>
    b.classList.toggle('on', +b.dataset.z === (win >= DUR ? 0 : win)));
  redraw();
}

function tickStep() {
  for (const s of [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800]) if (s * pps >= 70) return s;
  return 3600;
}

function curve(arr, colour, width, a, b) {
  const i0 = Math.max(0, Math.floor(a / STEP) - 1), i1 = Math.min(N - 1, Math.ceil(b / STEP) + 1);
  const stride = Math.max(1, Math.ceil((i1 - i0) / (plotW * 2)));
  ctx.beginPath(); ctx.strokeStyle = colour; ctx.lineWidth = width; ctx.lineJoin = 'round';
  let first = true;
  for (let i = i0; i <= i1; i += stride) {
    let v = arr[i];
    for (let k = 1; k < stride && i + k <= i1; k++)
      if (arr[i + k] !== null) v = v === null ? arr[i + k] : Math.max(v, arr[i + k]);
    if (v === null) { first = true; continue; }           // gap (silent AD)
    const px = X(i * STEP), py = Y(v);
    if (first) { ctx.moveTo(px, py); first = false; } else ctx.lineTo(px, py);
  }
  ctx.stroke();
}

function hline(v, colour, dash) {
  ctx.beginPath(); ctx.setLineDash(dash); ctx.strokeStyle = colour; ctx.lineWidth = 1.4;
  ctx.moveTo(ML, Y(v)); ctx.lineTo(ML + plotW, Y(v)); ctx.stroke(); ctx.setLineDash([]);
}

function inAD(t) { return D.speech.some(([s, e]) => t >= s && t <= e); }

function draw() {
  pending = false;
  const w = cv.width / dpr, a = t0(), b = a + win;
  ctx.clearRect(0, 0, w, H);
  ctx.font = '11px -apple-system, Segoe UI, Roboto, sans-serif';

  // dB grid
  ctx.fillStyle = C.axis; ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
  for (let v = YTOP; v >= YMIN; v -= 10) {
    ctx.strokeStyle = C.grid; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(ML, Y(v)); ctx.lineTo(ML + plotW, Y(v)); ctx.stroke();
    ctx.fillText(v, ML - 8, Y(v));
  }
  ctx.save(); ctx.translate(13, MT + (H - MT - MB) / 2); ctx.rotate(-Math.PI / 2);
  ctx.textAlign = 'center'; ctx.fillText('LUFS (momentary)', 0, 0); ctx.restore();

  ctx.save(); ctx.beginPath(); ctx.rect(ML, MT, plotW, H - MT - MB); ctx.clip();
  // AD lines
  for (const [s, e] of D.speech) {
    if (e < a || s > b) continue;
    const x0 = X(s), x1 = X(e);
    ctx.fillStyle = C.ad; ctx.fillRect(x0, MT, Math.max(1, x1 - x0), H - MT - MB);
    ctx.fillStyle = C.adEdge; ctx.fillRect(x0, H - MB - 5, Math.max(1, x1 - x0), 5);
  }
  // time grid
  const ts = tickStep();
  ctx.strokeStyle = C.grid;
  for (let t = Math.ceil(a / ts) * ts; t <= b; t += ts) {
    ctx.beginPath(); ctx.moveTo(X(t), MT); ctx.lineTo(X(t), H - MB); ctx.stroke();
  }
  hline(D.ad_level, C.lvl, [2, 3]);
  hline(D.threshold, C.thr, [8, 4]);
  // Ducked first, original on top: outside AD lines the two are identical, so
  // red only shows where ducking actually changed the episode.
  if (SHOW.ducked) curve(D.ducked, C.ducked, 2.0, a, b);
  if (SHOW.orig) curve(D.orig, C.orig, 1.3, a, b);
  if (SHOW.adv) curve(D.ad, C.adv, 1.7, a, b);
  ctx.restore();

  // time labels
  ctx.fillStyle = C.axis; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
  for (let t = Math.ceil(a / ts) * ts; t <= b + 1e-6; t += ts) ctx.fillText(fmt(t), X(t), H - MB + 8);
  ctx.strokeStyle = '#d5d9e2'; ctx.strokeRect(ML + 0.5, MT + 0.5, plotW - 1, H - MT - MB - 1);

  // hover read-out
  if (mouseX !== null && mouseX >= ML && mouseX <= ML + plotW) {
    const t = a + (mouseX - ML) / pps, i = Math.max(0, Math.min(N - 1, Math.round(t / STEP)));
    ctx.strokeStyle = '#1d2330'; ctx.globalAlpha = 0.35; ctx.beginPath();
    ctx.moveTo(mouseX, MT); ctx.lineTo(mouseX, H - MB); ctx.stroke(); ctx.globalAlpha = 1;
    const ad = inAD(t), duck = D.ducked[i] - D.orig[i], av = D.ad[i];
    const rows = [[fmt(t, true) + (ad ? '   AD playing' : ''), '#1d2330'],
                  ['Original     ' + D.orig[i].toFixed(1) + ' LUFS', C.orig],
                  ['After ducking ' + D.ducked[i].toFixed(1) + ' LUFS', C.ducked],
                  ['AD           ' + (av === null ? '  silent' : av.toFixed(1) + ' LUFS'), C.adv],
                  ['Ducking      ' + (duck >= 0 ? '+' : '') + duck.toFixed(1) + ' dB', '#1d2330']];
    if (av !== null) rows.push(['AD above bg  ' + (av - D.ducked[i] >= 0 ? '+' : '') +
                                (av - D.ducked[i]).toFixed(1) + ' dB', '#1d2330']);
    ctx.font = '12px ui-monospace, SFMono-Regular, Menlo, monospace';
    const bw = 250, bh = rows.length * 17 + 12;
    let bx = mouseX + 12; if (bx + bw > ML + plotW) bx = mouseX - 12 - bw;
    ctx.fillStyle = 'rgba(255,255,255,0.95)'; ctx.strokeStyle = '#d5d9e2';
    ctx.fillRect(bx, MT + 8, bw, bh); ctx.strokeRect(bx + 0.5, MT + 8.5, bw - 1, bh - 1);
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    rows.forEach(([txt, col], k) => { ctx.fillStyle = col; ctx.fillText(txt, bx + 9, MT + 15 + k * 17); });
    [[D.orig[i], C.orig, 'orig'], [D.ducked[i], C.ducked, 'ducked'], [av, C.adv, 'adv']]
      .filter(([v, , k]) => SHOW[k] && v !== null).forEach(([v, col]) => {
      ctx.fillStyle = col; ctx.beginPath(); ctx.arc(mouseX, Y(v), 3.5, 0, 7); ctx.fill();
    });
  }

  document.getElementById('pos').textContent = fmt(a) + ' to ' + fmt(Math.min(b, DUR)) + '  of  ' + fmt(DUR);
  drawOverview(a, b);
}

function drawOverview(a, b) {
  const w = ov.width / dpr, h = ov.height / dpr;
  octx.clearRect(0, 0, w, h);
  const ox = t => t / DUR * w, oy = v => 3 + (YTOP - Math.max(YMIN, Math.min(YTOP, v))) / (YTOP - YMIN) * (h - 10);
  octx.fillStyle = C.adEdge;
  for (const [s, e] of D.speech) octx.fillRect(ox(s), h - 5, Math.max(1, ox(e) - ox(s)), 5);
  const stride = Math.max(1, Math.ceil(N / w));
  octx.beginPath(); octx.strokeStyle = 'rgba(37,99,235,0.55)'; octx.lineWidth = 1;
  for (let i = 0; i < N; i += stride) {
    let v = D.orig[i]; for (let k = 1; k < stride && i + k < N; k++) v = Math.max(v, D.orig[i + k]);
    i ? octx.lineTo(ox(i * STEP), oy(v)) : octx.moveTo(0, oy(v));
  }
  octx.stroke();
  octx.fillStyle = 'rgba(29,35,48,0.08)'; octx.strokeStyle = '#1d2330'; octx.lineWidth = 1.2;
  octx.fillRect(ox(a), 0, Math.max(2, ox(b) - ox(a)), h);
  octx.strokeRect(ox(a) + 0.5, 0.5, Math.max(2, ox(b) - ox(a)) - 1, h - 1);
}

function redraw() { if (!pending) { pending = true; requestAnimationFrame(draw); } }
function goTo(centre) { sc.scrollLeft = Math.max(0, (centre - win / 2) * pps); redraw(); }

// Controls
const zb = document.getElementById('zooms');
ZOOMS.forEach(([z, label]) => {
  if (z && z >= DUR) return;
  const btn = document.createElement('button'); btn.textContent = label; btn.dataset.z = z;
  btn.onclick = () => { const c = t0() + win / 2; win = z ? z : DUR; layout(c); };
  zb.appendChild(btn);
});
document.getElementById('next').onclick = () => {
  const c = t0() + win / 2, hit = D.speech.find(([s]) => s > c + 0.5);
  if (hit) goTo(hit[0] + Math.min(win * 0.2, (hit[1] - hit[0]) / 2));
};
document.getElementById('prev').onclick = () => {
  const c = t0() + win / 2, hits = D.speech.filter(([s]) => s < c - 0.5);
  if (hits.length) { const h = hits[hits.length - 1]; goTo(h[0] + Math.min(win * 0.2, (h[1] - h[0]) / 2)); }
};
sc.addEventListener('scroll', redraw);
cv.addEventListener('mousemove', e => { mouseX = e.offsetX; redraw(); });
cv.addEventListener('mouseleave', () => { mouseX = null; redraw(); });
let dragging = false;
const ovJump = e => goTo(e.offsetX / ov.clientWidth * DUR);
ov.addEventListener('mousedown', e => { dragging = true; ovJump(e); });
ov.addEventListener('mousemove', e => { if (dragging) ovJump(e); });
window.addEventListener('mouseup', () => { dragging = false; });
window.addEventListener('resize', () => layout());

// Legend (bottom)
const tog = (k, colour, label) =>
  `<label><input type="checkbox" data-k="${k}" checked><i class="sw" style="border-color:${colour}"></i>${label}</label>`;
document.getElementById('legend').innerHTML = [
  tog('orig', C.orig, 'Original episode'),
  tog('ducked', C.ducked, 'Original after ducking'),
  tog('adv', C.adv, 'AD (at mixing level)'),
  `<span><i class="adbox"></i>AD playing</span>`,
  `<span><i class="sw dot" style="border-color:${C.lvl}"></i>AD level = episode median ${D.ad_level} LUFS</span>`,
  `<span><i class="sw dash" style="border-color:${C.thr}"></i>Background limit under AD ${D.threshold} LUFS</span>`
].join('');
document.querySelectorAll('#legend input').forEach(cb =>
  cb.addEventListener('change', () => { SHOW[cb.dataset.k] = cb.checked; redraw(); }));

layout(win / 2);
</script></body></html>
"""
