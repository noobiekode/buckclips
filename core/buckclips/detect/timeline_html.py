"""A self-contained HTML plot of every signal, the fused score and the candidates.

Opened in any browser with no network access: data is embedded and drawn on a
<canvas> with ~60 lines of vanilla JS. This is the main tool for tuning weights:
you can see which signals fired where, and why a moment was or wasn't picked.
"""

from __future__ import annotations

import html
import json

import numpy as np

from buckclips.models.candidates import Candidates, Timeline

_MAX_POINTS = 4000

_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>buckclips timeline: __TITLE__</title>
<style>
 :root { color-scheme: light dark; --bg:#fff; --fg:#1d1d1f; --muted:#8a8a8e; --short:#e5484d33;
         --long:#0091ff22; --line:#d0d0d5; }
 @media (prefers-color-scheme: dark) { :root { --bg:#111113; --fg:#ededef; --muted:#8a8a8e;
         --short:#e5484d44; --long:#0091ff33; --line:#2b2b30; } }
 body { margin:0; padding:16px; font:14px system-ui, sans-serif; background:var(--bg); color:var(--fg); }
 h1 { font-size:18px; margin:0 0 4px; } p { color:var(--muted); margin:0 0 12px; }
 canvas { width:100%; display:block; }
 table { border-collapse:collapse; margin-top:16px; width:100%; font-size:13px; }
 td, th { border-bottom:1px solid var(--line); padding:4px 8px; text-align:left; }
</style></head><body>
<h1>__TITLE__</h1>
<p>Normalised signal strengths (0–1), fused highlight score, and candidates
(<span style="color:#e5484d">red = shorts</span>, <span style="color:#0091ff">blue = long cuts</span>).
Chat lag applied: __LAG__.</p>
<canvas id="c"></canvas>
<table><thead><tr><th>id</th><th>start</th><th>end</th><th>score</th><th>categories</th>
<th>agreeing signals</th></tr></thead><tbody>__ROWS__</tbody></table>
<script>
const D = __DATA__;
const cv = document.getElementById('c'), ctx = cv.getContext('2d');
function fmt(t){const h=Math.floor(t/3600),m=Math.floor(t%3600/60),s=Math.floor(t%60);
  return (h?h+':':'')+String(m).padStart(h?2:1,'0')+':'+String(s).padStart(2,'0');}
function draw(){
  const rows = D.series.length + 1, rowH = 46, W = cv.clientWidth, H = rows*rowH + 24;
  cv.width = W*devicePixelRatio; cv.height = H*devicePixelRatio; cv.style.height = H+'px';
  ctx.setTransform(devicePixelRatio,0,0,devicePixelRatio,0,0);
  const css = getComputedStyle(document.documentElement), left = 130, plotW = W-left-8;
  const x = t => left + plotW * t / D.duration;
  for (const c of D.clips) { ctx.fillStyle = css.getPropertyValue(c.kind==='short'?'--short':'--long');
    ctx.fillRect(x(c.start), 0, Math.max(1, x(c.end)-x(c.start)), rows*rowH); }
  const all = [...D.series, {name:'FUSED', values:D.fused, color:'#e5484d'}];
  all.forEach((s, r) => { const y0 = r*rowH + 4, h = rowH-10;
    ctx.fillStyle = css.getPropertyValue('--fg'); ctx.font = '12px system-ui';
    ctx.fillText(s.name, 4, y0 + h/2 + 4);
    ctx.strokeStyle = css.getPropertyValue('--line'); ctx.beginPath();
    ctx.moveTo(left, y0+h); ctx.lineTo(left+plotW, y0+h); ctx.stroke();
    ctx.strokeStyle = s.color || '#0091ff'; ctx.lineWidth = 1.2; ctx.beginPath();
    const max = Math.max(1e-9, ...s.values) , n = s.values.length;
    s.values.forEach((v,i) => { const px = left + plotW*i/(n-1||1), py = y0 + h - h*v/max;
      i ? ctx.lineTo(px,py) : ctx.moveTo(px,py); }); ctx.stroke(); });
  ctx.fillStyle = css.getPropertyValue('--muted');
  for (let k=0;k<=8;k++){ const t=D.duration*k/8; ctx.fillText(fmt(t), x(t)-12, rows*rowH+16); }
}
addEventListener('resize', draw); draw();
</script></body></html>
"""


def _downsample(values: list[float]) -> list[float]:
    """Max-pool to at most ``_MAX_POINTS`` so peaks survive downsampling."""
    if len(values) <= _MAX_POINTS:
        return [round(v, 4) for v in values]
    arr = np.asarray(values)
    k = int(np.ceil(len(arr) / _MAX_POINTS))
    pad = (-len(arr)) % k
    arr = np.pad(arr, (0, pad))
    return [round(float(v), 4) for v in arr.reshape(-1, k).max(axis=1)]


def _ts(t: float) -> str:
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def render_timeline_html(title: str, duration: float, timeline: Timeline, cands: Candidates) -> str:
    """Build the HTML page (all user-provided text is escaped)."""
    data = {
        "duration": duration,
        "series": [{"name": n, "values": _downsample(v)} for n, v in timeline.strengths.items()],
        "fused": _downsample(timeline.fused),
        "clips": [
            {"kind": c.kind.value, "start": c.start, "end": c.end}
            for c in [*cands.short, *cands.long]
        ],
    }
    rows = "".join(
        f"<tr><td>{c.id}</td><td>{_ts(c.start)}</td><td>{_ts(c.end)}</td>"
        f"<td>{c.score:.3f}</td><td>{html.escape(', '.join(c.categories))}</td>"
        f"<td>{html.escape(', '.join(c.why.agreeing_signals))}</td></tr>"
        for c in [*cands.short, *cands.long]
    )
    lag = "none (no chat)" if timeline.chat_lag_s is None else f"{timeline.chat_lag_s:.1f}s"
    # json.dumps output is safe inside <script> once "</" can't close the tag.
    payload = json.dumps(data).replace("</", "<\\/")
    return (
        _TEMPLATE.replace("__TITLE__", html.escape(title))
        .replace("__LAG__", lag)
        .replace("__ROWS__", rows)
        .replace("__DATA__", payload)
    )
