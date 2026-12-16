"""The ``package`` stage: title, description, hashtags and thumbnail per clip (ADR 0026).

Runs after ``render``. Writes ``package.json`` plus, per clip, ``metadata.json`` and
``thumbnail.jpg`` next to ``video.mp4``. A clip whose plan, render and settings are
unchanged keeps its previous package, so re-runs never pay for the same text twice.
"""

from __future__ import annotations

import hashlib
import json

from buckclips.config import Settings
from buckclips.content import is_gaming, video_lines
from buckclips.media import MediaToolError, find_tools
from buckclips.models import (
    ClipFormat,
    ClipPackage,
    EditPlan,
    MediaFiles,
    Packages,
    PlanIndex,
    RenderedClips,
    RenderSources,
    SourceInfo,
    Transcript,
)
from buckclips.models.candidates import Candidate, Selection
from buckclips.package import text as pt
from buckclips.package.gallery import build_gallery
from buckclips.package.thumbnail import render_thumbnail, sharpest_time
from buckclips.pipeline import Stage, StageContext, read_model, write_model
from buckclips.pipeline.io import write_json_atomic
from buckclips.providers import (
    LLM,
    BudgetExceededError,
    ProviderError,
    ProviderUnavailableError,
    meter_from,
    provider_configured,
    provider_ready,
)
from buckclips.render.romanize import romanize_word

PACKAGE_JSON = "package.json"


def _clip_text(plan: EditPlan) -> str:
    if plan.captions is None:
        return ""
    return " ".join(w.text.strip() for w in plan.captions.shown_words() if w.text.strip())


def _key(plan: EditPlan, render_key: str, settings: Settings) -> str:
    """Changes when the clip, its metadata, the settings or the model's availability do.

    Availability matters: a clip packaged by the fallback must be redone once a key
    is added. A local model counts as available whether or not its server is running
    (:func:`provider_configured`), so stopping it doesn't redo finished clips;
    :func:`_upgradable` covers the other direction.
    """
    blob = json.dumps(
        {
            "model_ready": provider_configured(settings.models.package, settings),
            "render": render_key,
            "metadata": plan.metadata.model_dump(mode="json"),
            "package": settings.section_dump("package")["package"],
            "model": settings.models.package,
            "stage": PACKAGE.version,
        },
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


def _candidates(selection: Selection) -> dict[str, Candidate]:
    return {c.id: c for c in [*selection.short, *selection.long]}


def _llm_text(
    ctx: StageContext,
    llm: LLM,
    work: list[tuple[EditPlan, Candidate | None]],
    header: str,
    rule: str,
) -> dict[str, pt.PackageItem]:
    """Ask the package model for text, in batches.

    A bad reply for one batch leaves those clips to the fallback; no key or no budget
    stops asking for the rest.
    """
    cfg = ctx.settings.package
    out: dict[str, pt.PackageItem] = {}
    for i in range(0, len(work), cfg.batch_size):
        batch = work[i : i + cfg.batch_size]
        cards = []
        for plan, cand in batch:
            llm_why = (cand.why.llm or {}) if cand else {}
            cards.append(pt.clip_card(
                plan.id,
                "short, vertical" if plan.format is ClipFormat.SHORT_9X16 else "long, 16:9",
                plan.duration,
                pt.public_categories(cand.categories if cand else []),
                str(llm_why.get("hook") or "") or None,
                str(llm_why.get("rank_reason") or llm_why.get("reason") or "") or None,
                _clip_text(plan),
            ))  # fmt: skip
        try:
            res = llm.complete_json(
                "package",
                stage=ctx.stage_name,
                system=pt.SYSTEM,
                user=f"{header}\n\n"
                + pt.TASK.format(
                    max_tags=cfg.max_hashtags, language_rule=rule, clips="\n\n".join(cards)
                ),
                schema=pt.PackageBatch,
                # Measured ~270 output tokens per clip for Hinglish text with emoji
                # (Devanagari-heavy hooks cost more); keep twice that per clip.
                max_tokens=400 + pt.TOKENS_PER_CLIP * len(batch),
            )
        except (ProviderUnavailableError, BudgetExceededError) as exc:
            ctx.warn(f"titles use the simple fallback ({exc})")
            break
        except ProviderError as exc:
            ctx.warn(f"titles for {len(batch)} clips use the simple fallback ({exc})")
            continue
        ids = {p.id for p, _ in batch}
        out.update({item.id: item for item in res.items if item.id in ids})
    return out


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    settings = ctx.settings
    cfg = settings.package
    rendered = read_model(ws.path("clips/index.json"), RenderedClips)
    index = {e.id: e for e in read_model(ws.path("plans/index.json"), PlanIndex).plans}
    sources = read_model(ws.path("ranges.json"), RenderSources)
    source = read_model(ws.path("source.json"), SourceInfo)
    media = read_model(ws.path("media.json"), MediaFiles)
    tpath = ws.path("transcript.json")
    language = read_model(tpath, Transcript).language if tpath.exists() else None
    cands = _candidates(read_model(ws.path("selection.json"), Selection))
    out_path = ws.path(PACKAGE_JSON)
    previous = {c.id: c for c in read_model(out_path, Packages).clips} if out_path.exists() else {}
    result = Packages.new()
    if not cfg.enabled:
        result.notes.append("Packaging is off (package.enabled = false).")
        write_model(out_path, result)
        return

    plans: dict[str, EditPlan] = {}
    todo: list[tuple[EditPlan, Candidate | None]] = []
    upgrade = _upgradable(settings)  # a local model is back: redo fallback titles
    for clip in rendered.clips:
        plan = read_model(ws.path(index[clip.id].path), EditPlan)
        plans[clip.id] = plan
        old = previous.get(clip.id)
        if (
            old is None
            or old.key != _key(plan, clip.key, settings)
            or (upgrade and old.source == "fallback")
        ):
            todo.append((plan, cands.get(plan.provenance.candidate_id) if plan.provenance
                         else None))  # fmt: skip

    texts: dict[str, pt.PackageItem] = {}
    romanized = any(p.captions is not None and p.captions.display is not None
                    for p, _ in todo)  # fmt: skip
    if todo:
        llm = LLM(settings, meter_from(ctx.resources, settings, ws.path("llm_calls.jsonl")))
        ok, why = llm.available("package")
        if ok:
            header = "\n".join(video_lines(
                source.title, source.uploader,
                source.live_status.value if source.live_status else None,
                settings.detect.preset,
            ))  # fmt: skip
            ctx.progress(0.05, "writing titles")
            texts = _llm_text(ctx, llm, todo, header, pt.language_rule(language, romanized))
        else:
            result.notes.append(f"Titles use the simple fallback: {why}")
            if llm.may_return("package"):
                ctx.retry_next_run()

    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    total = max(1, len(rendered.clips))
    for n, clip in enumerate(rendered.clips):
        plan = plans[clip.id]
        key = _key(plan, clip.key, settings)
        old = previous.get(clip.id)
        if old is not None and old.key == key and not (upgrade and old.source == "fallback"):
            result.clips.append(old)
            continue
        ctx.progress(0.3 + 0.7 * n / total, f"packaging {clip.id}")
        cand = cands.get(plan.provenance.candidate_id) if plan.provenance else None
        cats = cand.categories if cand else []
        short = plan.format is ClipFormat.SHORT_9X16
        item = texts.get(clip.id)
        meta = plan.metadata  # hand-written metadata in the plan always wins
        if item is not None:
            title, caption, tags, who = item.title, item.caption, item.hashtags, "llm"
        else:
            hook = str((cand.why.llm or {}).get("hook") or "") if cand else ""
            if hook and plan.captions is not None and plan.captions.display is not None:
                # Captions are romanized for this stream; a Devanagari hook would clash.
                hook = " ".join(romanize_word(w) for w in hook.split())
            title = pt.fallback_title(hook or None, _clip_text(plan), cats)
            caption = title
            gaming = is_gaming(settings.detect.preset, source.title)
            tags = pt.fallback_hashtags(source.title, pt.public_categories(cats), gaming)
            who = "fallback"
        title = (meta.title or title).strip()
        caption = (meta.caption or caption).strip()
        tags = pt.finish_hashtags(meta.hashtags or tags, short, cfg.max_hashtags)

        thumb = thumb_time = None
        if cfg.thumbnail:
            span = plan.span
            peak = cand.peak if cand and span.start <= cand.peak < span.end else (
                span.start + span.duration / 2)  # fmt: skip
            try:
                thumb_time = sharpest_time(tools, ws, media, peak, span)
                path = ws.path(f"clips/{clip.id}/thumbnail.jpg")
                render_thumbnail(ws, settings, plan, sources.clips[clip.id], thumb_time, path,
                                 title if cfg.thumbnail_text else None)  # fmt: skip
                thumb = path.relative_to(ws.root).as_posix()
            except (MediaToolError, KeyError) as exc:
                ctx.warn(f"{clip.id}: no thumbnail ({exc})")
        pkg = ClipPackage(id=clip.id, title=title, caption=caption, hashtags=tags,
                          thumbnail=thumb, thumbnail_time=thumb_time, source=who,
                          key=key)  # fmt: skip
        write_json_atomic(ws.path(f"clips/{clip.id}/metadata.json"), {
            "title": pkg.title,
            "caption": pkg.caption,
            "hashtags": pkg.hashtags,
            "post_text": f"{pkg.caption}\n\n{pkg.hashtag_text()}".strip(),
            "thumbnail": "thumbnail.jpg" if thumb else None,
        })  # fmt: skip
        result.clips.append(pkg)
    write_model(out_path, result)
    build_gallery(ws)


def _upgradable(settings: Settings) -> bool:
    """Whether clips packaged by the fallback should be redone now: the package model
    is a local one (free to ask again) and its server answers."""
    from buckclips.providers import local

    model = settings.models.package
    return local.is_local(model) and provider_ready(model, settings)[0]


def _package_key(settings: Settings) -> object:
    return {"package_ready": provider_configured(settings.models.package, settings)}


PACKAGE = Stage(
    version=7,  # 2: budget/fallbacks/hashtags; 3: no emoji boxes; 4: no gender, no doubts;
    # 5: text fits the kind of video (not always gaming) and avoids AI-sounding phrases;
    # 6: no guessed speakers, no swearing; 7: no filler captions
    name="package",
    run=_run,
    inputs=("clips/index.json", "plans", "selection.json", "ranges.json"),
    outputs=(PACKAGE_JSON,),
    config_sections=("package",),
    extra_key=_package_key,
)
