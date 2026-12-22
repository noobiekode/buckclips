"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { api, CAPTION_FONTS, CaptionLook, Clip, fileUrl, fmtTime, TranscriptWord } from "@/lib/api";
import { Presets } from "./Presets";
import { CaptionStyles } from "./CaptionStyles";
import { PhoneOverlay, SAFE_ZONE_OPTIONS, SafeZoneId, Zone } from "./SafeZones";

interface Props {
  project: string;
  clip: Clip;
  sub?: string; // sub-project folder for live clips ("live/projects/d003/")
  sourceDuration?: number | null;
  hasFacecam?: boolean;
  defaultStyle?: string;
  /** Covered edges per app and the configured safe zone, for the phone-frame overlay. */
  safeZones?: Record<string, Zone>;
  safeZone?: SafeZoneId;
  onClose: () => void;
  onSaved: (rendering: boolean) => void;
  onError: (message: string) => void;
}

// Each card is a layout plus where its cam goes (see Layout in core/buckclips/models/edit_plan.py).
// "follow" re-tracks the crop on save: whoever is talking (cutting between people) or the action.
const LAYOUTS: {
  id: string;
  name: string;
  layout: string;
  pos: string;
  shape: string;
  needsCam: boolean;
  follow?: "speaker" | "action";
}[] = [
  { id: "stacked", name: "Cam on top", layout: "stacked", pos: "top", shape: "rect", needsCam: true },
  { id: "stacked-bottom", name: "Cam at bottom", layout: "stacked", pos: "bottom", shape: "rect", needsCam: true },
  { id: "inset", name: "Cam inset", layout: "inset", pos: "top", shape: "rect", needsCam: true },
  { id: "inset-left", name: "Cam top left", layout: "inset", pos: "top_left", shape: "rect", needsCam: true },
  { id: "inset-right", name: "Cam top right", layout: "inset", pos: "top_right", shape: "rect", needsCam: true },
  { id: "inset-circle", name: "Round cam", layout: "inset", pos: "top_right", shape: "circle", needsCam: true },
  { id: "speaker", name: "Follow speaker", layout: "crop", pos: "top", shape: "rect", needsCam: false, follow: "speaker" },
  { id: "split", name: "Two speakers", layout: "split", pos: "top", shape: "rect", needsCam: false },
  { id: "crop", name: "Follow action", layout: "crop", pos: "top", shape: "rect", needsCam: false, follow: "action" },
  { id: "blur", name: "Blurred fill", layout: "blur", pos: "top", shape: "rect", needsCam: false },
  { id: "fit", name: "Fit whole frame", layout: "fit", pos: "top", shape: "rect", needsCam: false },
];

function layoutCard(plan: { layout: string; cam_position?: string; cam_shape?: string; tracking?: string | null }): string {
  if (plan.layout === "crop") return plan.tracking === "speaker" ? "speaker" : "crop";
  const pos = plan.cam_position ?? "top";
  const shape = plan.cam_shape ?? "rect";
  const hit = LAYOUTS.find((l) => l.layout === plan.layout && (!l.needsCam || (l.pos === pos && l.shape === shape)));
  return hit?.id ?? plan.layout;
}
const CONTEXT_S = 30; // transcript shown around the clip, to extend it

/** Trim a clip by its words, change its text and look, then re-render it. */
export function ClipEditor({ project, clip, sub = "", sourceDuration, hasFacecam = false, defaultStyle, safeZones, safeZone, onClose, onSaved, onError }: Props) {
  const plan = clip.plan!;
  const [tab, setTab] = useState<"trim" | "text" | "style">("trim");
  const [start, setStart] = useState(plan.start);
  const [end, setEnd] = useState(plan.end);
  const [title, setTitle] = useState(clip.title);
  const [caption, setCaption] = useState(clip.caption);
  const [tags, setTags] = useState(clip.hashtags.map((t) => `#${t}`).join(" "));
  const [hook, setHook] = useState(plan.hook ?? "");
  const [layout, setLayout] = useState(layoutCard(plan));
  const initialStyle = plan.caption_style && plan.caption_style !== "default" ? plan.caption_style : (defaultStyle ?? "bold");
  const [style, setStyle] = useState(initialStyle);
  const initialLook = plan.caption_look ?? {};
  const [look, setLook] = useState<CaptionLook>(initialLook);
  const [allClips, setAllClips] = useState(false);
  const setLookPart = (part: Partial<CaptionLook>) =>
    setLook((cur) => {
      const next: CaptionLook = { ...cur, ...part };
      (Object.keys(next) as (keyof CaptionLook)[]).forEach((k) => next[k] === undefined && delete next[k]);
      return next;
    });
  const [words, setWords] = useState<TranscriptWord[] | null>(null);
  const [clickSets, setClickSets] = useState<"auto" | "start" | "end">("auto");
  const [saving, setSaving] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  const isShort = clip.format === "short_9x16";
  const [overlay, setOverlay] = useState<SafeZoneId | null>(null);
  const win0 = Math.max(0, plan.start - CONTEXT_S);
  const win1 = Math.min(sourceDuration ?? Infinity, plan.end + CONTEXT_S);

  useEffect(() => {
    api
      .transcript(project, win0, win1, sub)
      .then((t) => setWords(t.words))
      .catch(() => setWords([]));
  }, [project, sub, win0, win1]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const length = end - start;
  const timesChanged = Math.abs(start - plan.start) > 0.05 || Math.abs(end - plan.end) > 0.05;
  const lookChanged = JSON.stringify(look) !== JSON.stringify(initialLook);
  const styleChanged = style !== initialStyle || lookChanged || allClips;
  const layoutChanged = layout !== layoutCard(plan);
  const chosen = LAYOUTS.find((l) => l.id === layout);
  const tooShort = length < 1;
  const warn = tooShort
    ? "The clip must be at least 1 second long."
    : isShort && length > 180
      ? "That's long for a short; most platforms allow 60–180 s."
      : null;

  const clickWord = (w: TranscriptWord) => {
    const mid = (start + end) / 2;
    const which = clickSets === "auto" ? (w.start < mid ? "start" : "end") : clickSets;
    if (which === "start") setStart(Math.min(w.start, end - 1));
    else setEnd(Math.max(w.end, start + 1));
  };
  const nudge = (which: "start" | "end", by: number) => {
    const max = sourceDuration ?? Infinity;
    if (which === "start") setStart((v) => Math.max(0, Math.min(end - 1, v + by)));
    else setEnd((v) => Math.min(max, Math.max(start + 1, v + by)));
  };
  // The preview is the rendered clip, so its time 0 is the plan's start (one segment).
  const playhead = (which: "start" | "end") => {
    const t = videoRef.current?.currentTime;
    if (t == null) return;
    if (which === "start") setStart(Math.min(plan.start + t, end - 1));
    else setEnd(Math.max(plan.start + t, start + 1));
  };

  const [position, setPosition] = useState(0);
  const previewTime = plan.segments.reduce((state, segment) => {
    if (state.remaining < 0) return state;
    const remaining = state.remaining - (segment.end - segment.start);
    return { remaining, time: Math.min(segment.end, segment.start + state.remaining) };
  }, { remaining: position, time: plan.start + position }).time;
  const word = words?.find(w => w.start <= previewTime && w.end >= previewTime);
  const left = Math.min(win0, start);
  const span = Math.max(1, Math.max(win1, end) - left);
  const pct = (t: number) => `${((t - left) / span) * 100}%`;
  const groups = useMemo(() => {
    if (!words) return [];
    // Show a visible break where there's a long pause, so speech reads in phrases.
    const out: (TranscriptWord | "gap")[] = [];
    words.forEach((w, i) => {
      if (i > 0 && w.start - words[i - 1].end > 1.2) out.push("gap");
      out.push(w);
    });
    return out;
  }, [words]);

  async function save(render: boolean) {
    setSaving(true);
    try {
      await api.editPlan(
        project,
        clip.id,
        {
          ...(timesChanged ? { start: Math.round(start * 100) / 100, end: Math.round(end * 100) / 100 } : {}),
          title,
          caption,
          hashtags: tags.split(/[\s,]+/).filter(Boolean),
          ...(isShort && hook !== (plan.hook ?? "") ? { hook } : {}),
          ...(layoutChanged && chosen
            ? {
                layout: chosen.layout,
                ...(chosen.needsCam ? { cam_position: chosen.pos, cam_shape: chosen.shape } : {}),
                // Leaving the speaker crop needs a new track; other switches keep theirs.
                ...(chosen.follow === "speaker" || (chosen.follow && (plan.tracking === "speaker" || plan.layout === "split"))
                  ? { crop_follow: chosen.follow }
                  : {}),
              }
            : {}),
          ...(styleChanged && plan.caption_style !== null && !allClips
            ? { caption_style: style, ...(lookChanged ? { caption_look: look } : {}) }
            : {}),
        },
        sub,
      );
      if (allClips && plan.caption_style !== null) {
        await api.captionsForAll(project, { caption_style: style, caption_look: look }, sub);
      }
      if (render) await api.render(project, {}, sub);
      onSaved(render);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="editor" role="dialog" aria-label="Edit clip">
        <div className="editor-head">
          <b className="grow ellipsis">{clip.title}</b>
          <span className="chip">{isShort ? "9:16 short" : "16:9 long cut"}</span>
          <button className="btn ghost small" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
        <div className="editor-body">
          <div className="editor-preview">
            {clip.missing ? (
              <div className="missing" style={{ aspectRatio: isShort ? "9 / 16" : "16 / 9", borderRadius: 12 }}>
                Video not on disk; save and re-render to see it.
              </div>
            ) : (
              isShort ? (
                <div className="phone-frame">
                  <video onTimeUpdate={e => setPosition(e.currentTarget.currentTime)} ref={videoRef} controls playsInline src={fileUrl(project, clip.video, clip.version)} poster={clip.thumbnail ? fileUrl(project, clip.thumbnail, clip.version) : undefined} />
                  {overlay && safeZones?.[overlay] && <PhoneOverlay zone={safeZones[overlay]} app={overlay} />}
                </div>
              ) : (
                <video onTimeUpdate={e => setPosition(e.currentTarget.currentTime)} ref={videoRef} controls playsInline src={fileUrl(project, clip.video, clip.version)} poster={clip.thumbnail ? fileUrl(project, clip.thumbnail, clip.version) : undefined} />
              )
            )}
            {isShort && safeZones && !clip.missing && (
              <div className="overlay-bar" role="group" aria-label="Show what an app covers">
                <span className="small dim">Show app buttons:</span>
                {SAFE_ZONE_OPTIONS.filter((o) => o.id !== "none").map((o) => (
                  <button
                    key={o.id}
                    className={`chip ${overlay === o.id ? "accent" : ""}`}
                    style={{ cursor: "pointer" }}
                    aria-pressed={overlay === o.id}
                    onClick={() => setOverlay((v) => (v === o.id ? null : o.id))}
                  >
                    {o.id === "all" ? "All" : o.name.replace("YouTube ", "").replace("Instagram ", "")}
                    {o.id === safeZone && " ✓"}
                  </button>
                ))}
              </div>
            )}
            {tab === "style" && plan.caption_style !== null && (
              <div className="caption-proof" style={{
                fontWeight: look.font === "Poppins SemiBold" ? 600 : 900,
                textTransform: look.uppercase ? "uppercase" : "none",
                fontSize: 20 * (look.size ?? 1),
                color: "#" + (look.text ?? "ffffff"),
                textShadow: "0 2px 2px #" + (look.outline ?? "000000"),
              }}>
                {word ? "… " : "Your "}
                <span style={{ color: "#" + (look.accent ?? "ffd400") }}>{word?.text ?? "highlight"}</span>
              </div>
            )}
            <div className="small dim">Caption sample is approximate. The preview shows the clip as last rendered. Changes appear after re-rendering.</div>
          </div>
          <div className="editor-side">
            <div className="editor-tabs">
              <button className={tab === "trim" ? "on" : ""} onClick={() => setTab("trim")}>
                ✂ Trim
              </button>
              <button className={tab === "text" ? "on" : ""} onClick={() => setTab("text")}>
                Aa Text
              </button>
              <button className={tab === "style" ? "on" : ""} onClick={() => setTab("style")}>
                ◐ Style
              </button>
            </div>
            <div className="editor-pane">
              {tab === "trim" && (
                <>
                  <div className="timeline" title="Grey dashes: original clip. Yellow: your selection.">
                    <div className="orig" style={{ left: pct(plan.start), width: `calc(${pct(plan.end)} - ${pct(plan.start)})` }} />
                    <div className="sel" style={{ left: pct(start), width: `calc(${pct(end)} - ${pct(start)})` }} />
                    {(["start", "end"] as const).map(edge => (
                      <input key={edge} type="range" aria-label={"Trim " + edge}
                        min={left} max={left + span} step="0.1" value={edge === "start" ? start : end}
                        onChange={e => {
                          const t = e.currentTarget.valueAsNumber;
                          if (edge === "start") setStart(Math.min(t, end - 1));
                          else setEnd(Math.max(t, start + 1));
                        }} />
                    ))}
                    {!clip.missing && <i className="playhead" style={{ left: pct(previewTime) }} />}
                  </div>
                  <div className="row between">
                    <div className="row tight">
                      <span className="small dim">Start</span>
                      <button className="btn small" onClick={() => nudge("start", -1)}>−1s</button>
                      <b className="mono">{fmtTime(start)}.{Math.floor((start % 1) * 10)}</b>
                      <button className="btn small" onClick={() => nudge("start", 1)}>+1s</button>
                    </div>
                    <b>{length.toFixed(1)} s</b>
                    <div className="row tight">
                      <span className="small dim">End</span>
                      <button className="btn small" onClick={() => nudge("end", -1)}>−1s</button>
                      <b className="mono">{fmtTime(end)}.{Math.floor((end % 1) * 10)}</b>
                      <button className="btn small" onClick={() => nudge("end", 1)}>+1s</button>
                    </div>
                  </div>
                  {warn && <div className="notice warn small">{warn}</div>}
                  <div className="row">
                    <span className="small dim">Clicking a word sets</span>
                    <div className="seg">
                      {(["auto", "start", "end"] as const).map((m) => (
                        <button key={m} className={clickSets === m ? "on" : ""} onClick={() => setClickSets(m)}>
                          {m === "auto" ? "nearest edge" : m}
                        </button>
                      ))}
                    </div>
                    {plan.segments.length === 1 && !clip.missing && (
                      <>
                        <button className="btn small" onClick={() => playhead("start")}>⇤ Start at playhead</button>
                        <button className="btn small" onClick={() => playhead("end")}>End at playhead ⇥</button>
                      </>
                    )}
                  </div>
                  <div className="transcript">
                    {words === null && <span className="dim">Loading transcript…</span>}
                    {words !== null && words.length === 0 && (
                      <span className="dim">No speech found around this clip. Use the ±1s buttons to trim.</span>
                    )}
                    {groups.map((w, i) =>
                      w === "gap" ? (
                        <span key={`g${i}`} className="gap">
                          ·
                        </span>
                      ) : (
                        <span
                          key={i}
                          className={`w ${w.end > start && w.start < end ? "in" : "out"} ${Math.abs(w.start - start) < 0.01 || Math.abs(w.end - end) < 0.01 ? "edge" : ""}`}
                          title={fmtTime(w.start)}
                          onClick={() => clickWord(w)}
                        >
                          {w.text}
                        </span>
                      ),
                    )}
                  </div>
                  {plan.segments.length > 1 && timesChanged && (
                    <div className="small faint">This clip had jump cuts; trimming joins it into one continuous range.</div>
                  )}
                </>
              )}
              {tab === "text" && (
                <>
                  {isShort && (
                    <label className="field">
                      Hook (shown at the top for the first seconds)
                      <input
                        className="input"
                        value={hook}
                        onChange={(e) => setHook(e.target.value)}
                        maxLength={120}
                        placeholder="e.g. He did NOT see that coming"
                      />
                    </label>
                  )}
                  <label className="field">
                    Title
                    <input className="input" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} />
                  </label>
                  <label className="field">
                    Description
                    <textarea className="input" rows={6} value={caption} onChange={(e) => setCaption(e.target.value)} />
                  </label>
                  <label className="field">
                    Hashtags
                    <input className="input" value={tags} onChange={(e) => setTags(e.target.value)} placeholder="#gaming #clutch" />
                  </label>
                  <p className="small faint" style={{ margin: 0 }}>
                    Your text replaces the AI&apos;s and is also drawn on the thumbnail after re-rendering.
                  </p>
                </>
              )}
              {tab === "style" && (
                <>
                  {plan.caption_style !== null && (
                    <div>
                      <span className="pref-label">Captions</span>
                      <Presets label="brand kit" value={{ style, look }} apply={v => {
                        setStyle(v.style);
                        setLook(v.look);
                      }} />
                      <CaptionStyles value={style} onChange={setStyle} />
                      <div className="look">
                        <label>
                          <span>Font</span>
                          <select value={look.font ?? ""} onChange={(e) => setLookPart({ font: e.target.value || undefined })}>
                            <option value="">The style&apos;s font</option>
                            {CAPTION_FONTS.map((f) => (
                              <option key={f} value={f}>
                                {f}
                              </option>
                            ))}
                          </select>
                        </label>
                        {(
                          [
                            ["text", "Words"],
                            ["accent", "Active word"],
                            ["outline", "Outline"],
                          ] as const
                        ).map(([k, label]) => (
                          <label key={k}>
                            <span>{label}</span>
                            <span className="swatch">
                              <input
                                type="color"
                                value={`#${look[k] ?? (k === "outline" ? "000000" : k === "accent" ? "ffd400" : "ffffff")}`}
                                onChange={(e) => setLookPart({ [k]: e.target.value.slice(1).toUpperCase() })}
                              />
                              {look[k] ? (
                                <button className="btn ghost small" onClick={() => setLookPart({ [k]: undefined })} title="Back to the style's colour">
                                  Reset
                                </button>
                              ) : (
                                <span className="small faint">style</span>
                              )}
                            </span>
                          </label>
                        ))}
                        <label>
                          <span>Size {Math.round((look.size ?? 1) * 100)}%</span>
                          <input
                            type="range"
                            min={60}
                            max={160}
                            step={5}
                            value={Math.round((look.size ?? 1) * 100)}
                            onChange={(e) => {
                              const v = Number(e.target.value) / 100;
                              setLookPart({ size: v === 1 ? undefined : v });
                            }}
                          />
                        </label>
                        <label>
                          <span>Capitals</span>
                          <select
                            value={look.uppercase == null ? "" : look.uppercase ? "on" : "off"}
                            onChange={(e) => setLookPart({ uppercase: e.target.value === "" ? undefined : e.target.value === "on" })}
                          >
                            <option value="">As the style</option>
                            <option value="on">ALL CAPS</option>
                            <option value="off">As spoken</option>
                          </select>
                        </label>
                      </div>
                      <label className="check">
                        <input type="checkbox" checked={allClips} onChange={(e) => setAllClips(e.target.checked)} />
                        Use these captions on every clip of this project
                      </label>
                    </div>
                  )}
                  {isShort && (
                    <div>
                      <span className="pref-label">Layout</span>
                      <div className="layouts">
                        {LAYOUTS.map((l) => {
                          const off = l.needsCam && !hasFacecam;
                          return (
                            <button
                              key={l.id}
                              className={`layout-card ${layout === l.id ? "on" : ""}`}
                              disabled={off}
                              title={off ? "No facecam was found in this video" : undefined}
                              onClick={() => setLayout(l.id)}
                            >
                              <div className={`lay ${l.id}`}>
                                {l.id === "blur" && <div className="blurbg" />}
                                {l.id === "split" && (
                                  <>
                                    <div className="person a" />
                                    <div className="person b" />
                                  </>
                                )}
                                {l.id === "speaker" && (
                                  <>
                                    <div className="head" />
                                    <div className="body" />
                                  </>
                                )}
                                {l.needsCam && <div className="cam" />}
                                <div className="game" />
                              </div>
                              {l.name}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
            <div className="editor-foot">
              <button className="btn primary" disabled={saving || tooShort} onClick={() => save(true)}>
                {saving ? "Saving…" : "Save & re-render"}
              </button>
              <button className="btn" disabled={saving || tooShort} onClick={() => save(false)}>
                Save only
              </button>
              <span className="grow" />
              {(timesChanged || layoutChanged || styleChanged) && <span className="small faint">unsaved changes</span>}
              <button className="btn ghost" onClick={onClose}>
                Cancel
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
