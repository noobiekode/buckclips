"""``gallery.html``: a self-contained page to watch, check and copy every clip.

Written by the ``package`` stage (and ``buckclips gallery``) next to the clips, with
relative links only, so it works when opened straight from disk or served by any
static server. No scripts or styles are loaded from the internet.
"""

from __future__ import annotations

import html

from buckclips.models import (
    ClipFormat,
    ClipPackage,
    EditPlan,
    FacecamInfo,
    Packages,
    PlanIndex,
    RenderedClip,
    RenderedClips,
    SourceInfo,
)
from buckclips.models.candidates import Candidate, Selection
from buckclips.pipeline import Workspace, read_model
from buckclips.pipeline.io import write_text_atomic

GALLERY_HTML = "gallery.html"

_CSS = """
:root{--bg:#0d0f14;--card:#171a22;--line:#262b36;--text:#e8eaf0;--dim:#9aa3b2;--accent:#ffd400;
--chip:#222838;--ok:#3ddc84}
@media (prefers-color-scheme: light){:root{--bg:#f5f6f8;--card:#fff;--line:#e3e6ec;--text:#14171f;
--dim:#5b6475;--accent:#b88a00;--chip:#eef0f5;--ok:#1a8f4a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
header{padding:28px 20px 8px;max-width:1280px;margin:0 auto}
h1{margin:0 0 6px;font-size:24px}h2{max-width:1280px;margin:28px auto 10px;padding:0 20px;
font-size:17px;color:var(--dim);font-weight:600;text-transform:uppercase;letter-spacing:.06em}
.meta{color:var(--dim);font-size:14px}.meta a{color:var(--dim)}
.grid{display:grid;gap:18px;padding:0 20px;max-width:1280px;margin:0 auto}
.shorts{grid-template-columns:repeat(auto-fill,minmax(250px,1fr))}
.longs{grid-template-columns:repeat(auto-fill,minmax(420px,1fr))}
@media (max-width:480px){.longs{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;
display:flex;flex-direction:column}
video{width:100%;display:block;background:#000}.shorts video{aspect-ratio:9/16}
.longs video{aspect-ratio:16/9}
.body{padding:12px 14px 14px;display:flex;flex-direction:column;gap:8px;flex:1}
.title{font-weight:700;font-size:16px}.cap{color:var(--dim);font-size:14px}
.tags{color:var(--accent);font-size:13px;word-break:break-word}
.chips{display:flex;flex-wrap:wrap;gap:6px}.chip{background:var(--chip);border-radius:99px;
padding:2px 9px;font-size:12px;color:var(--dim)}
.row{display:flex;gap:8px;margin-top:auto;flex-wrap:wrap}
button,.btn{flex:1;min-width:90px;border:1px solid var(--line);background:var(--chip);
color:var(--text);border-radius:9px;padding:8px 10px;font:inherit;font-size:13px;cursor:pointer;
text-align:center;text-decoration:none}
button:hover,.btn:hover{border-color:var(--accent)}button.done{border-color:var(--ok);color:var(--ok)}
details{font-size:13px;color:var(--dim)}summary{cursor:pointer}
.empty{padding:20px;color:var(--dim);max-width:1280px;margin:0 auto}
footer{max-width:1280px;margin:30px auto;padding:0 20px 30px;color:var(--dim);font-size:13px}
"""

_JS = """
document.querySelectorAll('button[data-copy]').forEach(b=>b.addEventListener('click',async()=>{
  const t=b.getAttribute('data-copy');
  try{await navigator.clipboard.writeText(t)}catch(e){const a=document.createElement('textarea');
    a.value=t;document.body.appendChild(a);a.select();document.execCommand('copy');a.remove()}
  const o=b.textContent;b.textContent='Copied';b.classList.add('done');
  setTimeout(()=>{b.textContent=o;b.classList.remove('done')},1400)}));
"""


def _ts(t: float) -> str:
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _card(
    clip: RenderedClip, plan: EditPlan | None, pkg: ClipPackage | None, cand: Candidate | None
) -> str:
    e = html.escape
    title = pkg.title if pkg else clip.id
    caption = pkg.caption if pkg else ""
    tags = pkg.hashtag_text() if pkg else ""
    post = f"{caption}\n\n{tags}".strip()
    poster = f' poster="{e(pkg.thumbnail)}"' if pkg and pkg.thumbnail else ""
    chips = [f"{clip.duration:.0f}s"]
    if plan is not None:
        chips.append(f"from {_ts(plan.span.start)}")
        chips.append(plan.layout.kind)
    if cand is not None:
        chips.append(f"score {cand.score:.2f}")
        chips += cand.categories
    why = ""
    if cand is not None:
        llm = cand.why.llm or {}
        reason = str(llm.get("rank_reason") or llm.get("reason") or "")
        signals = ", ".join(cand.why.agreeing_signals) or "-"
        why = (f"<details><summary>Why this clip</summary><p>{e(reason)}</p>"
               f"<p>Signals that agreed: {e(signals)}</p></details>")  # fmt: skip
    thumb_btn = (f'<a class="btn" href="{e(pkg.thumbnail)}" download>Thumbnail</a>'
                 if pkg and pkg.thumbnail else "")  # fmt: skip
    return f"""<div class="card">
<video controls preload="metadata" playsinline src="{e(clip.path)}"{poster}></video>
<div class="body"><div class="title">{e(title)}</div>
{f'<div class="cap">{e(caption)}</div>' if caption and caption != title else ""}
{f'<div class="tags">{e(tags)}</div>' if tags else ""}
<div class="chips">{"".join(f'<span class="chip">{e(c)}</span>' for c in chips)}</div>
{why}
<div class="row"><button data-copy="{e(post)}">Copy post text</button>
<button data-copy="{e(title)}">Copy title</button>
<a class="btn" href="{e(clip.path)}" download>Video</a>{thumb_btn}</div></div></div>"""


def build_gallery(ws: Workspace) -> str | None:
    """Write ``gallery.html`` for a project with rendered clips; return its path."""
    clips_path = ws.path("clips/index.json")
    if not clips_path.exists():
        return None
    rendered = read_model(clips_path, RenderedClips)
    pkg_path = ws.path("package.json")
    pkgs = {p.id: p for p in read_model(pkg_path, Packages).clips} if pkg_path.exists() else {}
    plans: dict[str, EditPlan] = {}
    if ws.path("plans/index.json").exists():
        for entry in read_model(ws.path("plans/index.json"), PlanIndex).plans:
            if ws.path(entry.path).exists():
                plans[entry.id] = read_model(ws.path(entry.path), EditPlan)
    cands: dict[str, Candidate] = {}
    if ws.path("selection.json").exists():
        sel = read_model(ws.path("selection.json"), Selection)
        cands = {c.id: c for c in [*sel.short, *sel.long]}
    source = read_model(ws.path("source.json"), SourceInfo)

    def cand_for(clip_id: str) -> Candidate | None:
        plan = plans.get(clip_id)
        return cands.get(plan.provenance.candidate_id) if plan and plan.provenance else None

    shorts = [c for c in rendered.clips if c.format is ClipFormat.SHORT_9X16]
    longs = [c for c in rendered.clips if c.format is ClipFormat.LONG_16X9]
    e = html.escape
    extra = []
    if ws.path("timeline.html").exists():
        extra.append('<a href="timeline.html">timeline</a>')
    cam_path = ws.path("facecam.json")
    if cam_path.exists():
        cam = read_model(cam_path, FacecamInfo)
        if cam.debug_image:
            extra.append(f'<a href="{e(cam.debug_image)}">facecam check</a>')
    link = (f'<a href="{e(source.input)}">{e(source.platform)}</a>'
            if "://" in source.input else e(source.platform))  # fmt: skip

    def section(title: str, items: list[RenderedClip], cls: str) -> str:
        if not items:
            return ""
        cards = "\n".join(_card(c, plans.get(c.id), pkgs.get(c.id), cand_for(c.id))
                          for c in items)  # fmt: skip
        return f'<h2>{e(title)} ({len(items)})</h2><div class="grid {cls}">{cards}</div>'

    body = section("Shorts", shorts, "shorts") + section("Long cuts", longs, "longs")
    if not body:
        body = '<p class="empty">No clips were rendered for this project.</p>'
    notes = "".join(f"<p>{e(n)}</p>" for n in [*rendered.notes] if n)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(source.title)} · clips</title><style>{_CSS}</style></head><body>
<header><h1>{e(source.title)}</h1>
<div class="meta">{len(rendered.clips)} clips · {_ts(source.duration)} source · {link}
{(" · " + " · ".join(extra)) if extra else ""}</div></header>
{body}
<footer>{notes}<p>Made with buckclips. Only post clips you have the rights to.</p></footer>
<script>{_JS}</script></body></html>
"""
    out = ws.path(GALLERY_HTML)
    write_text_atomic(out, page)
    return str(out)


def build_live_gallery(ws: Workspace) -> str | None:
    """``gallery.html`` for a live session: every clip made while live, newest first.

    Manual clips and AI-window clips come first, then drafts (confirmed ones first;
    dropped drafts are shown last, marked, since they're kept on disk). Each clip's
    card comes from its own sub-project; paths are rewritten to the session folder.
    """
    from buckclips.models import LiveClip, LiveClips, LiveSession

    clips_path = ws.path("live/clips.json")
    if not clips_path.exists():
        return None
    live = read_model(clips_path, LiveClips)
    session = read_model(ws.path("live/session.json"), LiveSession)
    e = html.escape

    def card(c: LiveClip) -> str:
        project = Workspace(ws.path(c.project))
        index = project.path("clips/index.json")
        if not index.exists():
            return ""
        rendered = {r.id: r for r in read_model(index, RenderedClips).clips}
        pkgs = {}
        if project.path("package.json").exists():
            pkgs = {p.id: p for p in read_model(project.path("package.json"), Packages).clips}
        clip_id = c.id.split("-")[-1] if c.kind == "final" else next(iter(rendered), "")
        r = rendered.get(clip_id)
        if r is None:
            return ""
        prefix = c.project.rstrip("/") + "/"
        r = r.model_copy(update={"path": prefix + r.path})
        pkg = pkgs.get(clip_id)
        if pkg is not None and pkg.thumbnail:
            pkg = pkg.model_copy(update={"thumbnail": prefix + pkg.thumbnail})
        html_card = _card(r, None, pkg, None)
        badge = {"manual": "you clipped it", "final": "AI pick", "draft": f"{c.trigger} spike"}
        status = "" if c.status in ("ready",) else f" · {c.status}"
        label = f"{badge.get(c.kind, c.kind)} · at {_ts(c.start)}{status}"
        chip = f'<div class="chips"><span class="chip">{e(label)}</span>'
        return html_card.replace('<div class="chips">', chip, 1)

    order = {"manual": 0, "final": 1, "draft": 2}
    shown = [c for c in live.clips if c.video and c.status != "failed"]
    shown.sort(key=lambda c: (order.get(c.kind, 3), c.status == "dropped", -c.start))
    sections = []
    for title, kinds in (("Your clips", ("manual",)), ("AI picks", ("final",)),
                         ("Drafts (from spikes)", ("draft",))):  # fmt: skip
        cards = "\n".join(card(c) for c in shown if c.kind in kinds)
        if cards.strip():
            sections.append(f'<h2>{e(title)}</h2><div class="grid shorts">{cards}</div>')
    body = "".join(sections) or '<p class="empty">No clips were made in this session yet.</p>'
    title = session.title or session.channel or "Live session"
    extra = ""
    if ws.path("live/projects/best/gallery.html").exists():
        extra = ' · <a href="live/projects/best/gallery.html">best of the stream</a>'
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)} · live clips</title><style>{_CSS}</style></head><body>
<header><h1>{e(title)}</h1>
<div class="meta">live · {_ts(session.recorded_s)} recorded · {len(shown)} clips ·
AI spend ${live.spent_usd:.3f}{extra}</div></header>
{body}
<footer><p>Made with buckclips. Only post clips you have the rights to.</p></footer>
<script>{_JS}</script></body></html>
"""
    out = ws.path(GALLERY_HTML)
    write_text_atomic(out, page)
    return str(out)
