"use client";

import { Presets } from "@/components/Presets";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, CAPTION_STYLES, LANGUAGES, PRESET_LABELS, RunOptions, uploadFile } from "@/lib/api";
import { CaptionStyles } from "@/components/CaptionStyles";
import { SafeZoneId, SafeZonePicker } from "@/components/SafeZones";
import { useJobs, useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Icon } from "@/components/Icons";
import { ProjectCard } from "@/components/ProjectCard";
import { Toast, useToast } from "@/components/Toast";

type Length = NonNullable<RunOptions["clip_length"]>;

const LENGTHS: { id: Length; label: string; hint: string }[] = [
  { id: "auto", label: "Auto", hint: "Whatever the moment needs" },
  { id: "short", label: "Short", hint: "Under 35 s" },
  { id: "medium", label: "Medium", hint: "30–60 s" },
  { id: "long", label: "Long", hint: "45–90 s" },
];


/** The moments each stream type is tuned to catch, in one line. */
const KIND_HINTS: Record<string, string> = {
  default: "Clutches, screams and chat going off",
  fps: "Kills, clutches and fast fights",
  moba: "Team fights, steals and comebacks",
  horror: "Jump scares and screams",
  chatting: "Funny lines and hot takes",
};

/** Short names for the stream-type tabs; the strip under the box shows the full name. */
const TAB_LABELS: Record<string, string> = {
  default: "Any game",
  fps: "Shooter",
  moba: "MOBA",
  horror: "Horror",
  chatting: "Just chatting",
};

/** The detection signals the meter shows, in order: key, short label, what it is. */
const SIGNALS: [string, string, string][] = [
  ["audio.loudness", "Loud", "Loud moments"],
  ["audio.onset", "Bangs", "Sudden sounds: gunfire, hits, jump scares"],
  ["audio.voice", "Voice", "Excited voices: shouts and screams"],
  ["video.motion", "Motion", "Fast movement on screen"],
  ["video.cuts", "Cuts", "Scene changes: kill-cams and replays"],
  ["transcript.cues", "Words", "What is said: reactions and punchlines"],
  ["chat.velocity", "Chat", "Chat speeding up"],
  ["chat.hype", "Hype", "Emotes and reactions in chat"],
  ["external.viewer_clips", "Fans", "Moments viewers already clipped"],
  ["external.heatmap", "Replay", "YouTube's most replayed parts"],
];
/** The heaviest weight a built-in stream type gives a signal; full height on the meter. */
const WEIGHT_MAX = 1.5;

const PRESET_ORDER = ["default", "fps", "moba", "horror", "chatting"];

/** Known stream types in a fixed order (games first), then any custom ones. */
function orderPresets(presets: string[]): string[] {
  const rank = (p: string) => (PRESET_ORDER.includes(p) ? PRESET_ORDER.indexOf(p) : PRESET_ORDER.length);
  return [...presets].sort((a, b) => rank(a) - rank(b));
}

type Cat = "length" | "part" | "captions" | "extras" | "language";

// "1:20:00", "80:00", "4800" or "1h20m" → seconds; null when empty or not a time.
function parseTime(text: string): number | null {
  const t = text.trim().toLowerCase();
  if (!t) return null;
  if (/^\d+(\.\d+)?$/.test(t)) return Number(t);
  const clock = t.match(/^(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)$/);
  if (clock) return Number(clock[1] ?? 0) * 3600 + Number(clock[2]) * 60 + Number(clock[3]);
  const units = [...t.matchAll(/(\d+(?:\.\d+)?)\s*([hms])/g)];
  if (units.length && t.replace(/[\d.\shms]/g, "") === "") {
    return units.reduce((sum, [, v, u]) => sum + Number(v) * ({ h: 3600, m: 60, s: 1 } as Record<string, number>)[u], 0);
  }
  return null;
}

// Examples in the "find a moment" box, by what is being clipped.
const FIND_HINTS: Record<string, string> = {
  default: "Try “when I clutch the 1v4”",
  fps: "Try “the ace in the last round”",
  moba: "Try “the baron steal”",
  horror: "Try “the first jump scare”",
  chatting: "Try “when they talk about their first job”",
};

/** Create: pick a stream type on the tabs, paste a long video, generate. Options live in one panel. */
export default function Create() {
  const router = useRouter();
  const { health } = useSession();
  const settings = useLoad(() => api.settings(), []);
  const projects = useLoad(() => api.projects(), []);
  const jobs = useJobs();
  const s = settings.data;
  const [toast, showToast] = useToast();
  const [source, setSource] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [upload, setUpload] = useState<{ pct: number; abort: () => void } | null>(null);
  const [over, setOver] = useState(false);
  const [length, setLength] = useState<Length>("auto");
  const [preset, setPreset] = useState("default");
  const [style, setStyle] = useState("");
  const [captions, setCaptions] = useState(true);
  const [safeZone, setSafeZone] = useState<SafeZoneId | "">("");
  const [longCuts, setLongCuts] = useState(true);
  const [llm, setLlm] = useState(true);
  const [language, setLanguage] = useState("");
  const [find, setFind] = useState("");
  const [fromTime, setFromTime] = useState("");
  const [toTime, setToTime] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<Cat | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const composer = useRef<HTMLDivElement>(null);
  const localPaths = health?.features.local_paths ?? true;
  const hasVideo = !!file || !!source.trim();
  useEffect(() => {
    if (s?.detect.preset) setPreset(s.detect.preset);
    if (s?.captions.style) setStyle((v) => v || s.captions.style);
    if (s?.captions.safe_zone) setSafeZone((v) => v || (s.captions.safe_zone as SafeZoneId));
  }, [s?.detect.preset, s?.captions.style, s?.captions.safe_zone]);

  // Close the options panel on a click outside the composer or on Escape.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (composer.current && !composer.current.contains(e.target as Node)) setOpen(null);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(null);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  function pickFile(f: File | undefined | null) {
    if (!f) return;
    if (!f.type.startsWith("video/") && !/\.(mp4|mkv|mov|webm|flv|ts|m4v|avi)$/i.test(f.name)) {
      showToast("That isn't a video file.", true);
      return;
    }
    setFile(f);
    setSource("");
  }

  async function generate() {
    if (!hasVideo || busy) return;
    if (partBad) {
      setOpen("part");
      return;
    }
    setBusy(true);
    setOpen(null);
    try {
      let src = source.trim();
      if (file) {
        const up = uploadFile(file, (pct) => setUpload((u) => (u ? { ...u, pct } : u)));
        setUpload({ pct: 0, abort: up.abort });
        src = (await up.promise).id;
        setUpload(null);
      }
      const job = await api.run({
        source: src,
        llm,
        language: language || null,
        clip_length: length,
        preset: preset === s?.detect.preset ? null : preset,
        long_cuts: longCuts ? null : false,
        caption_style: captions ? style || null : "none",
        safe_zone: safeZone && safeZone !== s?.captions.safe_zone ? safeZone : null,
        find: find.trim() || null,
        from_time: fromTime.trim() || null,
        to_time: toTime.trim() || null,
      });
      if (job.project) router.push(`/project/?id=${encodeURIComponent(job.project)}`);
      else router.push("/jobs/");
    } catch (err) {
      setUpload(null);
      showToast(err instanceof Error ? err.message : String(err), true);
    } finally {
      setBusy(false);
    }
  }

  const styleName = captions ? (CAPTION_STYLES.find((c) => c.id === style)?.name ?? "Default") : "No";
  const fromS = parseTime(fromTime);
  const toS = parseTime(toTime);
  const partBad =
    (fromTime.trim() !== "" && fromS === null) ||
    (toTime.trim() !== "" && toS === null) ||
    (toS !== null && toS - (fromS ?? 0) < 30);
  const partLabel = fromTime.trim() || toTime.trim() ? `${fromTime.trim() || "start"}–${toTime.trim() || "end"}` : null;
  const summary = [
    partLabel,
    `${LENGTHS.find((l) => l.id === length)?.label} length`,
    `${styleName} captions`,
    longCuts ? "Long cuts" : null,
    language ? LANGUAGES.find(([v]) => v === language)?.[1] : null,
  ]
    .filter(Boolean)
    .join(" · ");
  // What the chosen stream type listens for (its real detection weights).
  const weights = s?.preset_weights?.[preset];
  const meter = weights ? SIGNALS.filter(([key]) => key in weights) : [];
  const recent = (projects.data?.projects ?? []).slice(0, 4);
  const active = jobs.filter((j) => j.status === "running" || j.status === "queued");
  const cats: { id: Cat; label: string; value: string; icon: (p: { className?: string }) => React.ReactElement }[] = [
    { id: "length", label: "Clip length", value: LENGTHS.find((l) => l.id === length)?.label ?? "Auto", icon: Icon.Clock },
    { id: "part", label: "Part of the video", value: partLabel ?? "All of it", icon: Icon.Film },
    { id: "captions", label: "Captions", value: styleName, icon: Icon.Captions },
    { id: "extras", label: "Extras", value: [longCuts && "Long cuts", llm && "AI"].filter(Boolean).join(", ") || "Off", icon: Icon.Wand },
    { id: "language", label: "Language", value: LANGUAGES.find(([v]) => v === language)?.[1] ?? "Auto", icon: Icon.Globe },
  ];

  return (
    <div className="create-page">
      <header className="hero">
        <div>
          <h1>Create <span className="mark">clips</span></h1>
          <p>Pick a stream type, then add a video to find highlights.</p>
        </div>
        <svg viewBox="0 0 220 76" aria-hidden="true">
          <rect x="80" y="6" width="80" height="64" rx="9" fill="var(--accent)" stroke="var(--edge)" strokeWidth="2" />
          {[8,14,24,12,30,42,22,14,8,18,32,50,28,36,54,42,20,32,14,8,16,26,10,6].map((h,i) => (
            <path key={i} d={`M${6+i*9} ${38-h/2}v${h}`} stroke={i >= 9 && i <= 16 ? "#141414" : "currentColor"} strokeWidth="5" strokeLinecap="round" />
          ))}
        </svg>
      </header>

      <div className="kind-tabs" role="radiogroup" aria-label="What are you clipping?">
        {orderPresets(s?.presets ?? PRESET_ORDER).map((p) => (
          <button
            key={p}
            role="radio"
            aria-checked={preset === p}
            data-kind={p}
            className={`kind-tab ${preset === p ? "on" : ""}`}
            title={`${PRESET_LABELS[p] ?? p}: ${(KIND_HINTS[p] ?? "its own mix of signals").toLowerCase()}`}
            onClick={() => setPreset(p)}
          >
            <i aria-hidden />
            <span className="ellipsis">{TAB_LABELS[p] ?? PRESET_LABELS[p] ?? p}</span>
          </button>
        ))}
      </div>
      <div
        ref={composer}
        className={`composer ${over ? "over" : ""}`}
        data-kind={preset}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          pickFile(e.dataTransfer.files?.[0]);
        }}
      >
        <label className="field-title" htmlFor={file ? undefined : "source"}>Video source</label>
        <div className="line-in">
          <span className="ico">
            <Icon.Link />
          </span>
          {file ? (
            <div className="file">
              <span className="ellipsis grow">{file.name}</span>
              <span className="small faint">{(file.size / 1024 ** 2).toFixed(0)} MB</span>
              <button className="btn small ghost" onClick={() => setFile(null)}>
                Remove
              </button>
            </div>
          ) : (
            <input
              className="link"
              id="source"
              aria-label="Video link"
              placeholder={localPaths ? "Paste a link or file path" : "Paste a video link"}
              value={source}
              onChange={(e) => setSource(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && generate()}
            />
          )}
          <input ref={fileInput} type="file" accept="video/*" hidden onChange={(e) => { pickFile(e.target.files?.[0]); e.target.value = ""; }} />
          <button className="pill" onClick={() => fileInput.current?.click()}>
            <Icon.Upload /> Upload
          </button>
        </div>
        <div className="source-help">YouTube, Twitch or Kick · Drop a video file anywhere in this box</div>
        <label className="field-title" htmlFor="moment">Find a moment <span>(optional)</span></label>
        <div className="line-in find-in">
          <span className="ico">
            <Icon.Search />
          </span>
          <input
            className="link"
            id="moment"
            placeholder={FIND_HINTS[preset] ?? FIND_HINTS.default}
            maxLength={300}
            value={find}
            onChange={(e) => setFind(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && generate()}
          />
        </div>
        {upload && (
          <div className="upload-bar">
            <div className="bar grow">
              <i style={{ width: `${Math.max(2, upload.pct * 100)}%` }} />
            </div>
            <span className="small dim tabular">{Math.round(upload.pct * 100)}%</span>
            <button className="btn ghost small" onClick={upload.abort}>
              Cancel
            </button>
          </div>
        )}
        <div className="bar-row">
          <button className={`pill ${open ? "on" : ""}`} onClick={() => setOpen(open ? null : "length")} aria-expanded={!!open}>
            <Icon.Sliders /> Options
            <span className="ellipsis">{summary}</span>
          </button>
          <span className="grow" />
          <button className="send" disabled={!hasVideo || busy || partBad} onClick={generate} aria-label="Generate clips" title="Generate clips (Enter)">
            {busy ? (upload ? "Uploading…" : "Starting…") : <>Generate clips <Icon.Send /></>}
          </button>
        </div>
        {open && (
          <div className="popover" role="region" aria-label="Clip options">
            <div className="cats">
              {cats.map((c) => (
                <button key={c.id} className={open === c.id ? "on" : ""} onClick={() => setOpen(c.id)}>
                  <c.icon />
                  <span>
                    <b>{c.label}</b>
                    <span>{c.value}</span>
                  </span>
                </button>
              ))}
            </div>
            <div className="pane">
              <Presets label="creator preset" value={{ preset, length, captions, style, safeZone, longCuts, language }}
                apply={(v) => {
                  if (!s?.presets.includes(v.preset)) return showToast("Stream type unavailable", true);
                  setPreset(v.preset);
                  setLength(v.length);
                  setCaptions(v.captions);
                  setStyle(v.style);
                  setSafeZone(v.safeZone);
                  setLongCuts(v.longCuts);
                  setLanguage(v.language);
                }} />
              {open === "length" && (
                <>
                  <h4>Clip length</h4>
                  <p className="sub">How long each vertical Short should be.</p>
                  <div className="options" role="radiogroup">
                    {LENGTHS.map((l) => (
                      <button
                        key={l.id}
                        role="radio"
                        aria-checked={length === l.id}
                        className={`tile hover option ${length === l.id ? "on" : ""}`}
                        onClick={() => setLength(l.id)}
                      >
                        <b>{l.label}</b>
                        <span>{l.hint}</span>
                      </button>
                    ))}
                  </div>
                </>
              )}
              {open === "part" && (
                <>
                  <h4>Part of the video</h4>
                  <p className="sub">
                    Only clip this part of a long stream. Only it is transcribed and analysed, so it is faster and the AI costs less. Times
                    like 1:20:00, 80:00 or 1h20m.
                  </p>
                  <div className="row nowrap part-times">
                    <label>
                      <span className="pref-label">From</span>
                      <input className="input" placeholder="start" value={fromTime} onChange={(e) => setFromTime(e.target.value)} aria-invalid={fromTime.trim() !== "" && fromS === null} />
                    </label>
                    <label>
                      <span className="pref-label">To</span>
                      <input className="input" placeholder="end" value={toTime} onChange={(e) => setToTime(e.target.value)} aria-invalid={toTime.trim() !== "" && toS === null} />
                    </label>
                    {(fromTime || toTime) && (
                      <button
                        className="btn small ghost"
                        onClick={() => {
                          setFromTime("");
                          setToTime("");
                        }}
                      >
                        Clear
                      </button>
                    )}
                  </div>
                  {partBad && <p className="sub warn-text">Use times like 1:20:00 or 80:00, with the end at least 30 seconds after the start.</p>}
                </>
              )}
              {open === "captions" && (
                <>
                  <div className="row nowrap" style={{ marginBottom: 12 }}>
                    <div className="grow">
                      <h4>Captions</h4>
                      <p className="sub" style={{ margin: 0 }}>
                        Word-by-word captions burned into every Short. You can change them per clip later.
                      </p>
                    </div>
                    <button className={`toggle ${captions ? "on" : ""}`} role="switch" aria-checked={captions} aria-label="Captions" onClick={() => setCaptions((v) => !v)} />
                  </div>
                  <div style={{ opacity: captions ? 1 : 0.4, pointerEvents: captions ? undefined : "none" }}>
                    <CaptionStyles value={style} onChange={setStyle} />
                    <h4 style={{ margin: "16px 0 4px" }}>Keep clear of</h4>
                    <p className="sub" style={{ margin: "0 0 10px" }}>
                      Apps cover the bottom and right of a Short with buttons and the description. Captions and the hook move out of the way.
                    </p>
                    <SafeZonePicker value={safeZone || "all"} onChange={setSafeZone} zones={s?.safe_zones} />
                  </div>
                </>
              )}
              {open === "extras" && (
                <>
                  <h4>Extras</h4>
                  <p className="sub">What else buckclips makes and uses.</p>
                  <div className="setting-row tile">
                    <div className="grow">
                      <b>Long cuts</b>
                      <span>Also make 5–10 minute 16:9 highlights for YouTube.</span>
                    </div>
                    <button className={`toggle ${longCuts ? "on" : ""}`} role="switch" aria-checked={longCuts} aria-label="Long cuts" onClick={() => setLongCuts((v) => !v)} />
                  </div>
                  <div className="setting-row tile">
                    <div className="grow">
                      <b>AI ranking</b>
                      <span>
                        {s?.llm_ready
                          ? `${s.models.rank.model.split("/").pop()} compares the moments, picks the best and writes titles (cap $${s.cost.max_usd_per_run.toFixed(2)} a run).`
                          : "Needs an AI key in Settings; without one, signals alone pick the clips."}
                      </span>
                    </div>
                    <button className={`toggle ${llm ? "on" : ""}`} role="switch" aria-checked={llm} aria-label="AI ranking" onClick={() => setLlm((v) => !v)} />
                  </div>
                </>
              )}
              {open === "language" && (
                <>
                  <h4>Spoken language</h4>
                  <p className="sub">Set it if detection gets it wrong, for example Hinglish.</p>
                  <select className="input" style={{ maxWidth: 280 }} value={language} onChange={(e) => setLanguage(e.target.value)}>
                    {LANGUAGES.map(([v, l]) => (
                      <option key={v} value={v}>
                        {l}
                      </option>
                    ))}
                  </select>
                </>
              )}
            </div>
          </div>
        )}

        <div className="tuned">
          <div className="tuned-text">
            <small>Tuned for</small>
            <b>{PRESET_LABELS[preset] ?? preset}</b>
            <span>{KIND_HINTS[preset] ?? "Its own mix of signals"}</span>
          </div>
          {weights && (
            <div
              className="eq"
              role="img"
              aria-label={`How much each signal counts: ${meter.map(([key, , long]) => `${long} ${weights[key]}`).join(", ")}`}
            >
              {meter.map(([key, short, long]) => (
                <div key={key} className="eq-col" title={`${long} (weight ${weights[key]})`}>
                  <div className="eq-bar">
                    <i style={{ height: `${Math.min(100, (weights[key] / WEIGHT_MAX) * 100)}%` }} />
                  </div>
                  <span>{short}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
      <div className="composer-foot">
        Only clip videos you own or have permission to use.
        {s && !s.llm_ready && !health?.features.accounts && (
          <div>Using audio, video and chat for highlights. <Link href="/settings/#keys" className="link">Add an AI key for richer titles</Link></div>
        )}
      </div>

      <div className="recent-head">
        <h2>Recent projects</h2>
        {recent.length > 0 && (
          <Link href="/library/" className="link small">
            See all
          </Link>
        )}
      </div>
      {projects.data && recent.length === 0 ? (
        <div className="panel row">
          <video className="demo-video" controls muted playsInline preload="metadata" src="/beat.mp4" />
          <div className="grow">
            <h3>Try a sample project</h3>
            <p className="small dim">45 seconds of synthetic beats. Generate clips to process it with your settings.</p>
            <button className="btn small" disabled={busy || hasVideo} onClick={async () => {
              try {
                const res = await fetch("/beat.mp4");
                if (!res.ok) throw new Error();
                pickFile(new File([await res.blob()], "Beat.mp4", { type: "video/mp4" }));
                composer.current?.scrollIntoView({ block: "center" });
              } catch { showToast("Could not load the sample video", true); }
            }}>Use sample video</button>
          </div>
        </div>
      ) : (
        <div className="grid projects">
          {recent.map((p) => (
            <ProjectCard
              key={p.id}
              p={p}
              job={active.find((j) => j.project === p.id)}
              onDelete={async () => {
                if (!window.confirm(`Delete “${p.title}” and all its clips? This can't be undone.`)) return;
                try {
                  await api.deleteProject(p.id);
                  projects.reload();
                } catch (e) {
                  showToast(e instanceof Error ? e.message : String(e), true);
                }
              }}
            />
          ))}
        </div>
      )}
      <Toast toast={toast} />
    </div>
  );
}
