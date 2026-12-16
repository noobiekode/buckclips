"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, CAPTION_STYLES, PRESET_LABELS, RunOptions, uploadFile } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Icon } from "@/components/Icons";
import { Toast, useToast } from "@/components/Toast";

const STEPS = ["Video", "Clips", "Captions", "Review"] as const;

const LENGTHS: { id: RunOptions["clip_length"]; label: string; hint: string }[] = [
  { id: "auto", label: "Auto", hint: "Whatever the moment needs" },
  { id: "short", label: "Short", hint: "Under 35 s" },
  { id: "medium", label: "Medium", hint: "30–60 s" },
  { id: "long", label: "Long", hint: "45–90 s" },
];

const LANGUAGES: [string, string][] = [
  ["", "Detect automatically"],
  ["en", "English"],
  ["hi", "Hindi / Hinglish"],
  ["es", "Spanish"],
  ["pt", "Portuguese"],
  ["de", "German"],
  ["fr", "French"],
  ["ja", "Japanese"],
  ["ko", "Korean"],
];

/** Create: a short wizard from a long video to a queued clipping run. */
export default function Create() {
  const router = useRouter();
  const { health } = useSession();
  const settings = useLoad(() => api.settings(), []);
  const s = settings.data;
  const [toast, showToast] = useToast();
  const [step, setStep] = useState(0);
  const [source, setSource] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [upload, setUpload] = useState<{ pct: number; abort: () => void } | null>(null);
  const [over, setOver] = useState(false);
  const [length, setLength] = useState<RunOptions["clip_length"]>("auto");
  const [preset, setPreset] = useState("default");
  const [style, setStyle] = useState("");
  const [captions, setCaptions] = useState(true);
  const [longCuts, setLongCuts] = useState(true);
  const [llm, setLlm] = useState(true);
  const [language, setLanguage] = useState("");
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const localPaths = health?.features.local_paths ?? true;
  const hasVideo = !!file || !!source.trim();

  useEffect(() => {
    if (s?.detect.preset) setPreset(s.detect.preset);
    if (s?.captions.style) setStyle((v) => v || s.captions.style);
  }, [s?.detect.preset, s?.captions.style]);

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
    if (!hasVideo) return;
    setBusy(true);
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

  // ⌘↵ / Ctrl+↵ generates from any step once there is a video.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && hasVideo && !busy) generate();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const next = () => (step < STEPS.length - 1 ? setStep(step + 1) : generate());

  return (
    <div style={{ maxWidth: 820, margin: "0 auto" }}>
      <div className="page-head">
        <div className="grow">
          <div className="eyebrow">Studio</div>
          <h1>Create clips</h1>
          <p className="desc">
            Pick a long video and a few options. buckclips listens to the audio, reads the chat and watches the action to find
            the moments worth posting, then cuts captioned 9:16 Shorts and long cuts.
          </p>
        </div>
      </div>

      <div className="stepper">
        {STEPS.map((name, i) => (
          <span key={name} style={{ display: "contents" }}>
            {i > 0 && <span className="line" />}
            <button
              className={`step ${i === step ? "on" : i < step ? "done" : ""}`}
              disabled={i > 0 && !hasVideo}
              onClick={() => setStep(i)}
            >
              <span className="n">{i < step ? "✓" : i + 1}</span>
              {name}
            </button>
          </span>
        ))}
      </div>

      {s && !s.llm_ready && !health?.features.accounts && (
        <div className="notice warn row" style={{ marginBottom: 12 }}>
          <span className="grow">
            <b>No AI key yet.</b> Clips are still found from audio, video and chat, with simpler titles.
          </span>
          <Link href="/settings/#keys" className="btn small">
            Add a key
          </Link>
        </div>
      )}

      <div
        className="panel create"
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          pickFile(e.dataTransfer.files?.[0]);
          setStep(0);
        }}
      >
        {step === 0 && (
          <>
            <div className="panel-head">
              <div className="grow">
                <h3>Choose a video</h3>
                <p>
                  A YouTube, Twitch or Kick link{localPaths ? ", a file on this computer" : ""}, or upload one. Streams of several
                  hours are fine.
                </p>
              </div>
            </div>
            <div className={`tile dropzone ${over ? "on" : ""}`}>
              <span className="icon-tile">
                <Icon.Upload />
              </span>
              <div className="grow">
                <b>{file ? file.name : "Add a long video"}</b>
                <div className="small faint">
                  {file ? `${(file.size / 1024 ** 2).toFixed(0)} MB, uploads when you generate` : "Drop a video file here, or paste a link below."}
                </div>
                {!file && (
                  <div className="source-chips">
                    <span className="chip">YouTube</span>
                    <span className="chip">Twitch VODs</span>
                    <span className="chip">Kick</span>
                    <span className="chip">MP4 · MKV · MOV</span>
                  </div>
                )}
              </div>
              {file && (
                <button className="btn small ghost" onClick={() => setFile(null)}>
                  Remove
                </button>
              )}
            </div>
            {!file && (
              <div className="drop">
                <span className="ico">
                  <Icon.Link />
                </span>
                <input
                  className="link"
                  autoFocus
                  placeholder={localPaths ? "YouTube, Twitch or Kick link, or a file path" : "YouTube, Twitch or Kick link"}
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.metaKey && !e.ctrlKey && source.trim()) setStep(1);
                  }}
                />
                <input ref={fileInput} type="file" accept="video/*" hidden onChange={(e) => pickFile(e.target.files?.[0])} />
                <button className="btn" onClick={() => fileInput.current?.click()}>
                  <Icon.Upload className="" /> Browse
                </button>
              </div>
            )}
            <div className="setting-row tile" style={{ marginTop: 12 }}>
              <div className="grow">
                <b>Spoken language</b>
                <span>Set it if detection gets it wrong (e.g. Hinglish).</span>
              </div>
              <select className="input" style={{ width: 200 }} value={language} onChange={(e) => setLanguage(e.target.value)}>
                {LANGUAGES.map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </div>
          </>
        )}

        {step === 1 && (
          <>
            <div className="panel-head">
              <div className="grow">
                <h3>Clips</h3>
                <p>How long each Short should be, and what kind of stream this is.</p>
              </div>
            </div>
            <span className="pref-label">Clip length</span>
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
            <span className="pref-label" style={{ marginTop: 18 }}>
              Stream type
            </span>
            <div className="options" role="radiogroup">
              {(s?.presets ?? ["default"]).map((p) => (
                <button
                  key={p}
                  role="radio"
                  aria-checked={preset === p}
                  className={`tile hover option ${preset === p ? "on" : ""}`}
                  onClick={() => setPreset(p)}
                >
                  <b>{PRESET_LABELS[p] ?? p}</b>
                </button>
              ))}
            </div>
            <div style={{ marginTop: 18 }}>
              <div className="setting-row tile">
                <div className="grow">
                  <b>Long cuts</b>
                  <span>Also make 5–10 minute 16:9 highlights for YouTube.</span>
                </div>
                <button className={`toggle ${longCuts ? "on" : ""}`} role="switch" aria-checked={longCuts} onClick={() => setLongCuts((v) => !v)} />
              </div>
              <div className="setting-row tile">
                <div className="grow">
                  <b>AI ranking</b>
                  <span>
                    {s?.llm_ready
                      ? "An AI model compares the candidates, picks the best and writes titles."
                      : "Needs an AI key in Settings; without one, signals alone pick the clips."}
                  </span>
                </div>
                <button className={`toggle ${llm ? "on" : ""}`} role="switch" aria-checked={llm} onClick={() => setLlm((v) => !v)} />
              </div>
            </div>
          </>
        )}

        {step === 2 && (
          <>
            <div className="panel-head">
              <div className="grow">
                <h3>Captions</h3>
                <p>Word-by-word captions burned into every Short. You can change the style per clip later.</p>
              </div>
              <button className={`toggle ${captions ? "on" : ""}`} role="switch" aria-checked={captions} onClick={() => setCaptions((v) => !v)} />
            </div>
            <div className="styles" style={{ opacity: captions ? 1 : 0.4, pointerEvents: captions ? undefined : "none" }}>
              {CAPTION_STYLES.map((c) => (
                <button key={c.id} className={`style-card ${style === c.id ? "on" : ""}`} onClick={() => setStyle(c.id)}>
                  <div className="sample">
                    <div className={`sample-text ${c.id}`}>
                      <span>no way </span>
                      <span className="hl">he</span>
                      <span> hit that</span>
                    </div>
                  </div>
                  <div className="meta">
                    <b className="small">{c.name}</b>
                    <div className="tiny faint">{c.hint}</div>
                  </div>
                </button>
              ))}
            </div>
          </>
        )}

        {step === 3 && (
          <>
            <div className="panel-head">
              <div className="grow">
                <h3>Review</h3>
                <p>Generate starts the run; you can follow it in Jobs and leave this page.</p>
              </div>
            </div>
            <dl className="review-list">
              <dt>Video</dt>
              <dd className="ellipsis">{file ? file.name : source.trim()}</dd>
              <dt>Clip length</dt>
              <dd>{LENGTHS.find((l) => l.id === length)?.label}</dd>
              <dt>Stream type</dt>
              <dd>{PRESET_LABELS[preset] ?? preset}</dd>
              <dt>Captions</dt>
              <dd>{captions ? (CAPTION_STYLES.find((c) => c.id === style)?.name ?? "Default") : "Off"}</dd>
              <dt>Long cuts</dt>
              <dd>{longCuts ? "Yes" : "No"}</dd>
              <dt>AI</dt>
              <dd>
                {llm && s?.llm_ready ? (
                  <>
                    {s.models.rank.model.split("/").pop()}
                    <span className="faint"> · cap ${s.cost.max_usd_per_run.toFixed(2)} a run</span>
                  </>
                ) : (
                  "Off (signals only)"
                )}
              </dd>
            </dl>
          </>
        )}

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
      </div>

      <div className="wizard-foot">
        {step > 0 && (
          <button className="btn ghost" onClick={() => setStep(step - 1)}>
            ← Back
          </button>
        )}
        <span className="grow small faint" style={{ textAlign: "right" }}>
          {!hasVideo ? "Add a video to continue." : "⌘↵ generates from any step"}
        </span>
        <button className="btn primary" disabled={!hasVideo || busy} onClick={next}>
          {busy ? (upload ? "Uploading…" : "Starting…") : step === STEPS.length - 1 ? "Generate clips" : `Next: ${STEPS[step + 1]} →`}
        </button>
      </div>
      <Toast toast={toast} />
    </div>
  );
}
