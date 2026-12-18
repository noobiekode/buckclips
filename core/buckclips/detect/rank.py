"""The ``detect.rank`` stage: LLM scoring, comparative rerank and vision review.

Everything here is optional. Without an API key, or once the run's cost cap is
reached, the stage keeps the signal-only ranking for whatever wasn't reviewed and
records why (ADR 0009). The final pick is always the top N by final score.
"""

from __future__ import annotations

import math
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from buckclips.config import Settings
from buckclips.detect import prompts
from buckclips.detect.candidates import wanted_counts, within
from buckclips.detect.find import (
    FIND_WEIGHT,
    Match,
    add_moments,
    match_of,
    pick_matches,
    transcript_lines,
)
from buckclips.detect.stage import load_analysis, moment_maker
from buckclips.media import find_tools, run_ffmpeg
from buckclips.models import Chapter, MediaFiles, Segment, SourceInfo, Transcript
from buckclips.models.candidates import Candidate, Candidates, ClipKind, Selection
from buckclips.models.signals import SignalIndex
from buckclips.pipeline import Stage, StageContext, read_model, write_model
from buckclips.providers import (
    LLM,
    BudgetExceededError,
    Image,
    ProviderError,
    ProviderUnavailableError,
    meter_from,
    provider_configured,
    provider_ready,
)

SELECTION_JSON = "selection.json"
LLM_LOG = "llm_calls.jsonl"
VISION_TILES = 8
_CONTEXT_BEFORE_S = 20.0
_CONTEXT_AFTER_S = 5.0
_LONG_EXCERPT_LINES = 60


def _ts(t: float) -> str:
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


@dataclass
class Card:
    """A candidate described as text for the LLM, plus its line-id → segment map."""

    cand: Candidate
    text: str
    lines: dict[str, Segment] = field(default_factory=dict)


def _chapter_at(chapters: list[Chapter], t: float) -> str | None:
    for c in chapters:
        if c.start <= t < c.end:
            return c.title or None
    return None


def build_card(
    c: Candidate, transcript: Transcript | None, source: SourceInfo, *, max_lines: int | None = None
) -> Card:
    """Render a candidate as a compact card: timing, signal evidence, transcript lines."""
    why = c.why
    top = sorted(why.contributions.items(), key=lambda kv: -kv[1].share)[:4]
    evidence = "; ".join(
        f"{name} {v.raw:g}{(' ' + v.unit) if v.unit else ''} ({v.z:+.1f}σ)" for name, v in top
    )
    lines: dict[str, Segment] = {}
    rendered: list[str] = []
    if transcript is not None:
        segs = [
            s
            for s in transcript.segments
            if s.end >= c.start - _CONTEXT_BEFORE_S and s.start <= c.end + _CONTEXT_AFTER_S
        ]
        if max_lines and len(segs) > max_lines:
            step = len(segs) / max_lines
            segs = [segs[int(i * step)] for i in range(max_lines)]
        for i, seg in enumerate(segs, 1):
            lid = f"L{i}"
            lines[lid] = seg
            marker = "" if c.start <= seg.start <= c.end else " (context)"
            rendered.append(f"{lid} [{_ts(seg.start)}]{marker} {seg.text.strip()}")
    game = _chapter_at(source.chapters, c.peak)
    header = (
        f"### Candidate {c.id} ({_ts(c.start)}–{_ts(c.end)}, {c.duration:.0f}s, peak {_ts(c.peak)})"
    )
    body = [
        header,
        *([f"Game/segment: {game}"] if game else []),
        f"Signals: {evidence or 'none'}",
        f"Agreeing signals: {', '.join(why.agreeing_signals) or 'none'}",
        f"Chat/transcript reactions: {', '.join(c.categories) or 'none'}",
        "Transcript:" if rendered else "Transcript: (no speech)",
        *rendered,
    ]
    return Card(cand=c, text="\n".join(body), lines=lines)


def _batches(items: list[Card], size: int) -> Iterable[list[Card]]:
    # Near-equal batch sizes so a lone tail candidate isn't judged without peers.
    if not items:
        return
    n = math.ceil(len(items) / size)
    per = math.ceil(len(items) / n)
    for i in range(0, len(items), per):
        yield items[i : i + per]


def _frame_grid(
    settings: Settings, media_path: Path, c: Candidate, out: Path
) -> tuple[Path, list[float]]:
    """Extract ``VISION_TILES`` frames across the clip and tile them into one JPEG."""
    tools = find_tools(settings.paths.ffmpeg, settings.paths.ffprobe)
    out.parent.mkdir(parents=True, exist_ok=True)
    times = [c.start + (c.end - c.start) * (i + 0.5) / VISION_TILES for i in range(VISION_TILES)]
    with tempfile.TemporaryDirectory() as tmp:
        for i, t in enumerate(times):
            run_ffmpeg(
                tools,
                [
                    "-ss",
                    f"{t:.3f}",
                    "-i",
                    str(media_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=392:-2",
                    "-update",
                    "1",
                    "-q:v",
                    "4",
                    str(Path(tmp) / f"f{i + 1:02d}.jpg"),
                ],
            )
        # 4×2 grid ≈ 1568 px wide: inside Claude's preferred image size, readable tiles
        run_ffmpeg(
            tools,
            [
                "-i",
                str(Path(tmp) / "f%02d.jpg"),
                "-vf",
                "tile=4x2",
                "-frames:v",
                "1",
                "-update",
                "1",  # write one still image, not an image sequence
                "-q:v",
                "3",
                str(out),
            ],
        )
    return out, times


def _apply_lines(c: Candidate, card: Card, item: prompts.RankItem, settings: Settings) -> list[str]:
    """Apply LLM-chosen line boundaries if they keep the clip valid. Returns notes."""
    notes: list[str] = []
    sc = settings.detect.short
    start, end = c.start, c.end
    if item.start_line and item.start_line in card.lines:
        start = max(0.0, card.lines[item.start_line].start - 0.1)
    if item.end_line and item.end_line in card.lines:
        end = card.lines[item.end_line].end + 0.3
    if (start, end) == (c.start, c.end):
        return notes
    limits = (
        (sc.min_s, sc.max_s)
        if c.kind is ClipKind.SHORT
        else (settings.detect.long.min_s * 0.9, settings.detect.long.max_s * 1.1)
    )
    if start < c.peak < end and limits[0] <= end - start <= limits[1]:
        notes.append(f"LLM moved boundaries to {item.start_line or '-'}..{item.end_line or '-'}")
        c.start, c.end = round(start, 3), round(end, 3)
    else:
        notes.append("LLM boundary suggestion ignored (would drop the peak or break length)")
    return notes


def estimate_cost(ws_root: Path, settings: Settings) -> dict[str, Any]:
    """Worst-case LLM cost of ``detect.rank`` for an already-detected project.

    Returns a dict with ``total_usd``, per-role estimates and ``ready`` (credentials
    present), for the CLI's confirmation prompt.
    """
    cands = read_model(ws_root / "candidates.json", Candidates)
    n_short, _ = wanted_counts(
        settings.detect, read_model(ws_root / "source.json", SourceInfo).duration
    )
    tpath = ws_root / "transcript.json"
    chars = 0
    if settings.detect.find.strip() and tpath.exists():
        chars = sum(len(s.text) + 16 for s in read_model(tpath, Transcript).segments)
    return _estimate(settings, len(cands.short), n_short, bool(cands.long), chars)


def _search_calls(chars: int) -> int:
    """Bulk calls the find search makes for a transcript of ``chars`` characters."""
    return math.ceil(chars / 12000) if chars else 0


def estimate_per_hour(settings: Settings) -> dict[str, Any]:
    """Typical worst-case LLM cost of an hour of video with the current models.

    For the Settings page. Assumes three candidates per wanted short, which is
    about what detection finds on an hour of gameplay. Local models count as free.
    """
    n_short, _ = wanted_counts(settings.detect, 3600.0)
    return _estimate(settings, 3 * n_short, n_short, True)


def _estimate(
    settings: Settings, shorts: int, n_short: int, has_long: bool, search_chars: int = 0
) -> dict[str, Any]:
    """Worst-case cost per role. ``search_chars``: transcript the find search reads."""
    from buckclips.providers import CostMeter

    meter = CostMeter(settings)
    cfg = settings.detect.rank
    # The find search (detect.find) adds clips, so allow for scoring twice as many.
    if search_chars:
        shorts += 2 * n_short
    bulk_calls = math.ceil(shorts / cfg.batch_size) + (1 if has_long else 0)
    rank_pool = min(shorts, max(1, round(n_short * 2)))
    vision_calls = min(shorts, max(1, math.ceil(n_short * 1.5))) if cfg.vision else 0
    m = settings.models
    est = {
        "bulk": bulk_calls * meter.cost(m.bulk, 4000, cfg.max_tokens_bulk)
        + _search_calls(search_chars) * meter.cost(m.bulk, 1500 + 12000 // 4, cfg.max_tokens_bulk),
        "rank": (
            meter.cost(m.rank, 600 * rank_pool + 1500, cfg.max_tokens_rank) if shorts else 0.0
        ),
        "vision": vision_calls * meter.cost(m.vision, 3000, cfg.max_tokens_vision),
    }
    roles = {"bulk", "rank"} | ({"vision"} if cfg.vision else set())
    ready = all(provider_ready(getattr(m, r), settings)[0] for r in roles)
    return {
        "total_usd": round(sum(est.values()), 4),
        "by_role": est,
        "ready": ready,
        "enabled": cfg.enabled,
    }


def _run(ctx: StageContext) -> None:
    ws = ctx.workspace
    settings = ctx.settings
    cfg = settings.detect.rank
    source = read_model(ws.path("source.json"), SourceInfo)
    cands = read_model(ws.path("candidates.json"), Candidates)
    tpath = ws.path("transcript.json")
    transcript = read_model(tpath, Transcript) if tpath.exists() else None
    n_short, n_long = wanted_counts(settings.detect, source.duration)
    language = (transcript.language if transcript else None) or "the stream's language"
    index_path = ctx.workspace.path("signals/index.json")
    available = read_model(index_path, SignalIndex).signals if index_path.exists() else {}
    header = prompts.stream_header(
        source.title,
        transcript.language if transcript else None,
        available,
        uploader=source.uploader,
        live_status=source.live_status.value if source.live_status else None,
        preset=settings.detect.preset,
    )

    meter = meter_from(ctx.resources, settings, ws.path(LLM_LOG))
    llm = LLM(settings, meter)
    notes: list[str] = []
    partial: str | None = None
    llm_scores: dict[str, float] = {}
    vision_bonus: dict[str, float] = {}
    rejected: set[str] = set()
    llm_used = vision_used = False

    def stop(reason: str) -> None:
        nonlocal partial
        partial = partial or reason
        ctx.mark_partial(reason)

    shorts = [c.model_copy(deep=True) for c in cands.short]
    longs = [c.model_copy(deep=True) for c in cands.long]
    find = settings.detect.find.strip()
    cards = {c.id: build_card(c, transcript, source) for c in shorts}
    ready, why_not = llm.available("bulk")

    if not cfg.enabled:
        notes.append("LLM ranking disabled (detect.rank.enabled = false)")
    elif not ready:
        notes.append(f"LLM ranking skipped: {why_not}. Clips are ranked by signals only.")
        if llm.may_return("bulk"):
            ctx.retry_next_run()
    else:
        try:
            # 0) the described moment, looked for in the transcript by the cheap model
            if find and transcript is not None and n_short:
                ctx.progress(0.02, "looking for the described moment")
                hits = search_transcript(llm, ctx.stage_name, header, find, transcript,
                                         settings, limit=2 * n_short)  # fmt: skip
                if hits:
                    an = load_analysis(ws, settings.detect)
                    shorts = add_moments(shorts, hits, prefix="a",
                                         make=moment_maker(an, settings.detect, source.duration),
                                         max_overlap=settings.detect.short.max_overlap)  # fmt: skip
                    cards = {c.id: build_card(c, transcript, source) for c in shorts}
                notes.append(
                    f'the AI found "{find}" in {len(hits)} place(s) of the transcript'
                    if hits
                    else f'the AI didn\'t find "{find}" in the transcript; clips are '
                    "judged on how well they show it"
                )

            # 1) every candidate scored in near-equal batches by the cheap model
            score_task = prompts.SCORE_TASK + (f"\n\n{prompts.find_note(find)}" if find else "")
            batches = list(_batches(list(cards.values()), cfg.batch_size))
            for i, batch in enumerate(batches):
                ctx.progress(0.05 + 0.4 * i / max(1, len(batches)), "LLM scoring candidates")
                res = llm.complete_json(
                    "bulk",
                    stage=ctx.stage_name,
                    system=prompts.SYSTEM,
                    user=f"{header}\n\n{score_task}\n\n" + "\n\n".join(card.text for card in batch),
                    schema=prompts.BatchScores,
                    max_tokens=cfg.max_tokens_bulk,
                )
                for item in res.items:
                    if item.id not in cards:
                        continue  # ignore ids the model invented
                    llm_scores[item.id] = item.score / 100
                    c = cards[item.id].cand
                    c.why.llm = {
                        "batch_score": item.score,
                        "category": item.category,
                        "keep": item.keep,
                        "reason": item.reason,
                    }
                    if find and item.match is not None:
                        c.why.llm["match"] = item.match
                    if item.category not in c.categories:
                        c.categories.insert(0, item.category)
                    if not item.keep:
                        rejected.add(item.id)
            llm_used = True

            # 2) one comparative rerank of the best, by the stronger model
            pool = sorted(
                (c for c in shorts if c.id not in rejected),
                key=lambda c: (
                    -(0.5 * c.signal_score + 0.5 * llm_scores.get(c.id, 0))
                    - (match_of(c) if find else 0.0)
                ),
            )
            pool = pool[: max(1, round(n_short * 2))]
            if pool:
                ctx.progress(0.5, "LLM comparative ranking")
                res_r = llm.complete_json(
                    "rank",
                    stage=ctx.stage_name,
                    system=prompts.SYSTEM,
                    user=f"{header}\n\n"
                    + prompts.RERANK_TASK.format(language=language)
                    + (f"\n\n{prompts.find_rank_note(find)}" if find else "")
                    + "\n\n"
                    + "\n\n".join(cards[c.id].text for c in pool),
                    schema=prompts.Rerank,
                    max_tokens=cfg.max_tokens_rank,
                )
                for ranked in res_r.ranking:
                    if ranked.id not in cards:
                        continue
                    c = cards[ranked.id].cand
                    llm_scores[ranked.id] = ranked.score / 100
                    c.why.llm = {
                        **(c.why.llm or {}),
                        "rank_score": ranked.score,
                        "hook": ranked.hook,
                        "rank_reason": ranked.reason,
                    }
                    c.why.boundary_notes += _apply_lines(c, cards[ranked.id], ranked, settings)

            # 3) vision review of the strongest candidates
            media = read_model(ws.path("media.json"), MediaFiles)
            vision_ok, vision_why = llm.available("vision")
            if cfg.vision and media.proxy and vision_ok:
                top = sorted(pool, key=lambda c: -llm_scores.get(c.id, 0))
                top = top[: max(1, math.ceil(n_short * 1.5))]
                for i, c in enumerate(top):
                    ctx.progress(0.6 + 0.35 * i / len(top), "vision review")
                    grid, times = _frame_grid(
                        settings, ws.path(media.proxy), c, ws.path(f"detect/frames/{c.id}.jpg")
                    )
                    try:
                        v = llm.complete_json(
                            "vision",
                            stage=ctx.stage_name,
                            system=prompts.SYSTEM,
                            user=prompts.VISION_TASK.format(
                                n=VISION_TILES, first=_ts(times[0]), last=_ts(times[-1])
                            ),
                            schema=prompts.VisionVerdict,
                            images=[Image(grid)],
                            max_tokens=cfg.max_tokens_vision,
                        )
                    except ProviderError as exc:
                        if isinstance(exc, ProviderUnavailableError):
                            raise
                        c.why.vision = {"error": str(exc)[:200]}
                        continue
                    c.why.vision = v.model_dump()
                    vision_used = True
                    if v.scene in prompts.REJECT_SCENES:
                        rejected.add(c.id)
                        c.why.boundary_notes.append(f"rejected by vision review: {v.scene}")
                        continue
                    vision_bonus[c.id] = {"yes": 1.0, "unclear": 0.5, "no": 0.0}[v.notable]
                    tile = v.action_starts_at_tile
                    # A model can name a tile past the grid (the schema allows 16 for
                    # other grid sizes); that is no answer, not a reason to fail.
                    if tile and 2 < tile <= len(times):
                        # trim a dead lead-in, keeping a little setup before the action
                        new_start = times[tile - 1] - settings.detect.short.pre_roll_min_s
                        if new_start > c.start and c.end - new_start >= settings.detect.short.min_s:
                            c.why.boundary_notes.append(
                                f"vision trimmed lead-in {new_start - c.start:.1f}s"
                            )
                            c.start = round(new_start, 3)
            elif cfg.vision and not vision_ok:
                notes.append(f"vision review skipped: {vision_why}")
                if llm.may_return("vision"):
                    ctx.retry_next_run()

            # 4) long cuts scored by the cheap model on sampled transcript excerpts
            if longs:
                ctx.progress(0.96, "LLM scoring long cuts")
                lcards = {
                    c.id: build_card(c, transcript, source, max_lines=_LONG_EXCERPT_LINES)
                    for c in longs
                }
                res_l = llm.complete_json(
                    "bulk",
                    stage=ctx.stage_name,
                    system=prompts.SYSTEM,
                    user=f"{header}\n\nThese are 5-10 minute 16:9 segments "
                    "(e.g. a full match or boss fight), not shorts. Judge them as a "
                    "self-contained long video.\n\n"
                    + prompts.SCORE_TASK
                    + "\n\n"
                    + "\n\n".join(card.text for card in lcards.values()),
                    schema=prompts.BatchScores,
                    max_tokens=cfg.max_tokens_bulk,
                )
                for item in res_l.items:
                    if item.id in lcards:
                        llm_scores[item.id] = item.score / 100
                        lcards[item.id].cand.why.llm = item.model_dump()
                        if not item.keep:
                            rejected.add(item.id)
        except BudgetExceededError as exc:
            stop(str(exc))
        except ProviderError as exc:
            # Partial LLM results already gathered are still used.
            ctx.warn(f"LLM ranking stopped: {exc}")
            notes.append(f"LLM ranking stopped early: {exc}")

    def final(c: Candidate, max_signal: float) -> float:
        sig = c.signal_score / max_signal if max_signal > 0 else 0.0
        w = cfg.weights
        if not llm_used:
            return sig
        if c.id not in llm_scores:
            # Not reviewed (e.g. budget ran out): use a neutral LLM prior so an
            # unreviewed clip can't outrank reviewed ones just by skipping review.
            return (w.signal * sig + w.llm * 0.5) / (w.signal + w.llm)
        if c.id in vision_bonus:
            total = w.signal + w.llm + w.vision
            return (
                w.signal * sig + w.llm * llm_scores[c.id] + w.vision * vision_bonus[c.id]
            ) / total
        return (w.signal * sig + w.llm * llm_scores[c.id]) / (w.signal + w.llm)

    def pick(pool: list[Candidate], n: int) -> list[Candidate]:
        max_sig = max((c.signal_score for c in pool), default=0.0)
        for c in pool:
            base = final(c, max_sig)
            if find and c.kind is ClipKind.SHORT:
                # Clips that show the moment asked for come first (ADR 0038).
                base = FIND_WEIGHT * match_of(c) + (1 - FIND_WEIGHT) * base
            c.score = round(base, 4)
        kept = [c for c in pool if c.id not in rejected]
        if len(kept) < n:  # never return nothing just because the LLM was picky
            kept += sorted((c for c in pool if c.id in rejected), key=lambda c: -c.score)[
                : n - len(kept)
            ]
        return sorted(kept, key=lambda c: -c.score)[:n]

    if find and n_short:
        shown = sum(match_of(c) >= 0.5 for c in pick(shorts, n_short))
        notes.append(f'looking for "{find}": {shown} of the shorts show it')
    selection = Selection.new(
        # The AI's trims end 0.3 s after a line, which may be past the end of the media.
        short=within(pick(shorts, n_short), source.duration),
        long=within(pick(longs, n_long), source.duration),
        llm_used=llm_used,
        vision_used=vision_used,
        partial_reason=partial,
        cost_usd=round(meter.spent_usd, 6),
        notes=notes,
    )
    write_model(ws.path(SELECTION_JSON), selection)


def search_transcript(
    llm: LLM,
    stage: str,
    header: str,
    query: str,
    transcript: Transcript,
    settings: Settings,
    *,
    limit: int,
) -> list[Match]:
    """Places in the transcript where the described moment happens, by the bulk model.

    The transcript goes in chunks of numbered lines; the model answers with line ids
    only (it never invents times), which map back to the lines' own times.
    """
    max_s = settings.detect.short.max_s
    found: list[Match] = []
    for chunk in transcript_lines(transcript):
        lines = dict(chunk)
        text = "\n".join(f"{lid} [{_ts(seg.start)}] {seg.text.strip()}" for lid, seg in chunk)
        res = llm.complete_json(
            "bulk",
            stage=stage,
            system=prompts.SYSTEM,
            user=f"{header}\n\n{prompts.FIND_SEARCH_TASK.format(query=query, limit=limit)}"
            f"\n\n{text}",
            schema=prompts.FoundMoments,
            max_tokens=settings.detect.rank.max_tokens_bulk,
        )
        for m in res.moments:
            a, b = lines.get(m.start_line), lines.get(m.end_line)
            if a is None or m.relevance < 50:
                continue  # an id the model invented, or a weak guess
            end = b.end if b is not None and b.end > a.start else a.end
            end = min(end, a.start + max_s)
            said = " ".join(seg.text.strip() for seg in lines.values()
                            if a.start <= seg.start < end)  # fmt: skip
            found.append(Match(a.start, end, round(m.relevance / 100, 2), "ai", said,
                               m.reason))  # fmt: skip
    return pick_matches(found, limit)


def _keys_present(settings: Settings) -> object:
    """Cache-key extra: re-run when credentials appear/disappear or models change.

    Not when a local model server stops or starts: see :func:`provider_configured`.
    """
    roles = ("bulk", "rank", "vision")
    return {r: provider_configured(getattr(settings.models, r), settings) for r in roles}


DETECT_RANK = Stage(
    name="detect.rank",
    run=_run,
    inputs=("source.json", "transcript.json", "candidates.json", "media.json", "signals"),
    outputs=(SELECTION_JSON,),
    config_sections=("detect", "models"),
    extra_key=_keys_present,
    version=3,  # 3: detect.find (the moment asked for) steers the ranking
)
