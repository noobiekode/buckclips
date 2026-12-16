"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import {
  api,
  CAPTION_STYLES,
  fileUrl,
  fmtAgo,
  fmtTime,
  Job,
  PRESET_LABELS,
  ProjectSummary,
  RunOptions,
  SettingsView,
  STAGE_LABELS,
  STAGE_ORDER,
  uploadFile,
} from "@/lib/api";
import { useJobs, useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { jobLabel, JobMeta } from "@/components/JobProgress";
import { Toast, useToast } from "@/components/Toast";

const STATUS: Record<string, { label: string; cls: string }> = {
  done: { label: "Ready", cls: "ok" },
  partial: { label: "Ready", cls: "ok" },
  running: { label: "Working", cls: "accent" },
  live: { label: "LIVE", cls: "live" },
  failed: { label: "Failed", cls: "bad" },
  cancelled: { label: "Stopped", cls: "" },
  incomplete: { label: "Not finished", cls: "warn" },
  new: { label: "Queued", cls: "" },
};

export default function Home() {
  const router = useRouter();
  const { me } = useSession();
  const [toast, showToast] = useToast();
  const jobs = useJobs();
  const projects = useLoad(() => api.projects(), []);
  const settings = useLoad(() => api.settings(), []);

  // Refresh the project list when a job starts or finishes.
  const seen = useRef("");
  useEffect(() => {
    const key = jobs.map((j) => `${j.id}:${j.status}:${j.project}`).join(",");
    if (key !== seen.current) {
      seen.current = key;
      projects.reload();
    }
  }, [jobs, projects]);

  const active = jobs.filter((j) => j.status === "running" || j.status === "queued");
  const recentFailed = jobs
    .filter((j) => j.status === "failed" && j.finished_at && Date.now() - Date.parse(j.finished_at) < 3600_000)
    .slice(0, 3);
  const list = projects.data?.projects ?? [];
  const jobFor = (p: ProjectSummary) => active.find((j) => j.project === p.id);

  return (
    <>
      <Create
        settings={settings.data}
        onStarted={(j) => (j.project ? router.push(`/project/?id=${encodeURIComponent(j.project)}`) : projects.reload())}
        onError={(m) => showToast(m, true)}
      />
      {settings.data && !settings.data.llm_ready && !me && (
        <p className="small dim" style={{ margin: "12px 4px 0" }}>
          No AI key yet: clips are still found from audio, video and chat, with simpler titles.{" "}
          <Link href="/settings/">Add a key</Link> for smarter picks.
        </p>
      )}

      {(active.filter((j) => !list.some((p) => p.id === j.project)).length > 0 || recentFailed.length > 0) && (
        <>
          <h2>Working on</h2>
          <div className="panel">
            {active
              .filter((j) => !list.some((p) => p.id === j.project))
              .map((j) => (
                <div key={j.id} className="job">
                  <span className={`chip ${j.kind === "live" ? "live" : "accent"}`}>{j.status === "queued" ? "Queued" : jobLabel(j)}</span>
                  <span className="grow small ellipsis">{String(j.params.source ?? j.params.url ?? "")}</span>
                  <JobMeta job={j} />
                  <button className="btn small ghost" onClick={() => api.cancel(j.id)}>
                    Cancel
                  </button>
                </div>
              ))}
            {recentFailed.map((j) => (
              <div key={j.id} className="job">
                <span className="chip bad">Failed</span>
                <div className="grow stack" style={{ gap: 2 }}>
                  <b className="small ellipsis">{String(j.params.source ?? j.params.url ?? j.project ?? jobLabel(j))}</b>
                  <span className="small" style={{ color: "var(--bad)" }}>
                    {j.error}
                  </span>
                  {j.hint && <span className="small dim">{j.hint}</span>}
                </div>
                {j.project && list.some((p) => p.id === j.project) && (
                  <Link className="btn small" href={`/project/?id=${encodeURIComponent(j.project)}`}>
                    Open
                  </Link>
                )}
              </div>
            ))}
          </div>
        </>
      )}

      <h2>
        Your projects {list.length > 0 && <span className="chip">{list.length}</span>}
      </h2>
      {projects.error && <div className="notice bad">Can&apos;t reach the buckclips server: {projects.error}</div>}
      {projects.data && list.length === 0 && (
        <div className="panel empty">
          <div className="big">🎬</div>
          <b>No projects yet</b>
          Paste a YouTube, Twitch or Kick link above, or drop in a video file.
        </div>
      )}
      <div className="grid projects">
        {list.map((p) => (
          <ProjectCard
            key={p.id}
            p={p}
            job={jobFor(p)}
            onDelete={async () => {
              if (!window.confirm(`Delete “${p.title}” and all its clips? This can't be undone.`)) return;
              try {
                await api.deleteProject(p.id);
                projects.reload();
                showToast("Project deleted");
              } catch (e) {
                showToast(e instanceof Error ? e.message : String(e), true);
              }
            }}
          />
        ))}
      </div>
      <Toast toast={toast} />
    </>
  );
}

function stageProgress(job: Job): { label: string; pct: number | null } {
  const p = job.progress ?? {};
  if (job.status === "queued") return { label: "Waiting in line", pct: null };
  if (!p.stage) return { label: "Starting", pct: null };
  const idx = STAGE_ORDER.indexOf(p.stage);
  const within = p.kind === "finished" ? 1 : (p.fraction ?? 0);
  const pct = idx >= 0 && job.kind === "run" ? ((idx + within) / STAGE_ORDER.length) * 100 : null;
  return { label: STAGE_LABELS[p.stage] ?? p.stage, pct };
}

function ProjectCard({ p, job, onDelete }: { p: ProjectSummary; job?: Job; onDelete: () => void }) {
  const st = job ? { label: job.kind === "live" ? "LIVE" : "Working", cls: job.kind === "live" ? "live" : "accent" } : (STATUS[p.status] ?? { label: p.status, cls: "" });
  const prog = job && job.kind !== "live" ? stageProgress(job) : null;
  return (
    <div className="card pcard">
      {!job && (
        <button className="del" title="Delete project" onClick={onDelete}>
          🗑
        </button>
      )}
      <Link href={`/project/?id=${encodeURIComponent(p.id)}`} style={{ textDecoration: "none" }}>
        <div className="thumb" style={p.thumbnail ? { backgroundImage: `url("${fileUrl(p.id, p.thumbnail)}")` } : undefined}>
          {!p.thumbnail && (p.kind === "live" ? "◉" : "▶")}
          <span className={`badge chip ${st.cls}`}>{st.label}</span>
          {p.clip_count > 0 && !prog && <span className="count">{p.clip_count} clips</span>}
          {prog && (
            <div className="progress-overlay">
              <div className="row between">
                <b>{prog.label}…</b>
                {prog.pct != null && <span>{Math.round(prog.pct)}%</span>}
              </div>
              <div className={`bar ${prog.pct == null ? "indet" : ""}`}>
                <i style={{ width: `${Math.max(4, prog.pct ?? 35)}%` }} />
              </div>
            </div>
          )}
        </div>
        <div className="body">
          <div className="ptitle">{p.title}</div>
          <div className="row tight small dim">
            {p.kind === "live" && <span className="chip live">live</span>}
            <span>{fmtTime(p.duration)}</span>
            {p.uploader && (
              <>
                <span>·</span>
                <span className="ellipsis" style={{ maxWidth: 130 }}>
                  {p.uploader}
                </span>
              </>
            )}
            <span className="grow" />
            <span className="faint">{fmtAgo(p.updated_at)}</span>
          </div>
        </div>
      </Link>
    </div>
  );
}

const LENGTHS: { id: RunOptions["clip_length"]; label: string }[] = [
  { id: "auto", label: "Auto" },
  { id: "short", label: "< 35s" },
  { id: "medium", label: "30–60s" },
  { id: "long", label: "45–90s" },
];

function Create({ settings, onStarted, onError }: { settings: SettingsView | null; onStarted: (j: Job) => void; onError: (m: string) => void }) {
  const { health } = useSession();
  const [source, setSource] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [upload, setUpload] = useState<{ pct: number; abort: () => void } | null>(null);
  const [over, setOver] = useState(false);
  const [showPrefs, setShowPrefs] = useState(false);
  const [length, setLength] = useState<RunOptions["clip_length"]>("auto");
  const [preset, setPreset] = useState("default");
  const [style, setStyle] = useState("");
  const [longCuts, setLongCuts] = useState(true);
  const [llm, setLlm] = useState(true);
  const [language, setLanguage] = useState("");
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const localPaths = health?.features.local_paths ?? true;

  useEffect(() => {
    if (settings?.detect.preset) setPreset(settings.detect.preset);
  }, [settings?.detect.preset]);

  function pickFile(f: File | undefined | null) {
    if (!f) return;
    if (!f.type.startsWith("video/") && !/\.(mp4|mkv|mov|webm|flv|ts|m4v|avi)$/i.test(f.name)) {
      onError("That isn't a video file.");
      return;
    }
    setFile(f);
    setSource("");
  }

  async function go(e?: React.FormEvent) {
    e?.preventDefault();
    if (!file && !source.trim()) return;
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
        preset: preset === settings?.detect.preset ? null : preset,
        long_cuts: longCuts ? null : false,
        caption_style: style || null,
      });
      setFile(null);
      setSource("");
      onStarted(job);
    } catch (err) {
      setUpload(null);
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="create"
      onSubmit={go}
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
      <h1>
        Turn your stream into <span className="gradient-text">viral clips</span>
      </h1>
      <p className="sub">
        Paste a YouTube, Twitch or Kick link, or drop a video. buckclips listens to the audio, reads the chat and watches the
        action to find the moments worth posting, then cuts 9:16 Shorts with captions and long cuts.
      </p>
      <div className={`drop ${over ? "over" : ""}`}>
        <span className="ico">🔗</span>
        {file ? (
          <div className="grow row nowrap" style={{ padding: "10px 6px" }}>
            <span className="chip violet">video</span>
            <b className="ellipsis">{file.name}</b>
            <span className="faint small">{(file.size / 1024 ** 2).toFixed(0)} MB</span>
            <button type="button" className="btn ghost small" onClick={() => setFile(null)}>
              ✕
            </button>
          </div>
        ) : (
          <input
            className="link"
            autoFocus
            placeholder={localPaths ? "Paste a link, a file path, or drop a video here" : "Paste a link or drop a video here"}
            value={source}
            onChange={(e) => setSource(e.target.value)}
          />
        )}
        <input ref={fileInput} type="file" accept="video/*" hidden onChange={(e) => pickFile(e.target.files?.[0])} />
        {!file && (
          <button type="button" className="btn" onClick={() => fileInput.current?.click()}>
            ⬆ Upload
          </button>
        )}
        <button className="btn primary big" disabled={busy || (!file && !source.trim())}>
          {busy ? (upload ? "Uploading…" : "Starting…") : "Get clips"}
        </button>
      </div>
      {upload && (
        <div className="upload-bar">
          <div className="bar grow">
            <i style={{ width: `${Math.max(2, upload.pct * 100)}%` }} />
          </div>
          <span className="small dim">{Math.round(upload.pct * 100)}%</span>
          <button type="button" className="btn ghost small" onClick={upload.abort}>
            Cancel
          </button>
        </div>
      )}
      <div className="row" style={{ marginTop: 14 }}>
        <button type="button" className="btn ghost small" onClick={() => setShowPrefs((s) => !s)}>
          {showPrefs ? "▾" : "▸"} Clip preferences
        </button>
        {!showPrefs && (
          <span className="small faint">
            {LENGTHS.find((l) => l.id === length)?.label} · {PRESET_LABELS[preset] ?? preset} · {style || settings?.captions.style || "bold"} captions
            {longCuts ? " · long cuts" : ""}
          </span>
        )}
      </div>
      {showPrefs && (
        <div className="prefs">
          <div>
            <span className="pref-label">Clip length</span>
            <div className="seg">
              {LENGTHS.map((l) => (
                <button type="button" key={l.id} className={length === l.id ? "on" : ""} onClick={() => setLength(l.id)}>
                  {l.label}
                </button>
              ))}
            </div>
          </div>
          <div>
            <span className="pref-label">Game type</span>
            <select className="input" value={preset} onChange={(e) => setPreset(e.target.value)}>
              {(settings?.presets ?? ["default"]).map((p) => (
                <option key={p} value={p}>
                  {PRESET_LABELS[p] ?? p}
                </option>
              ))}
            </select>
          </div>
          <div>
            <span className="pref-label">Caption style</span>
            <div className="seg">
              {CAPTION_STYLES.map((s) => (
                <button type="button" key={s.id} title={s.hint} className={(style || settings?.captions.style) === s.id ? "on" : ""} onClick={() => setStyle(s.id)}>
                  {s.name}
                </button>
              ))}
            </div>
          </div>
          <div>
            <span className="pref-label">Spoken language</span>
            <select className="input" value={language} onChange={(e) => setLanguage(e.target.value)}>
              <option value="">Detect automatically</option>
              <option value="en">English</option>
              <option value="hi">Hindi / Hinglish</option>
              <option value="es">Spanish</option>
              <option value="pt">Portuguese</option>
              <option value="de">German</option>
              <option value="fr">French</option>
              <option value="ja">Japanese</option>
              <option value="ko">Korean</option>
            </select>
          </div>
          <div>
            <span className="pref-label">Also make</span>
            <label className="check">
              <button type="button" className={`toggle ${longCuts ? "on" : ""}`} onClick={() => setLongCuts((v) => !v)} aria-pressed={longCuts} />
              5–10 min long cuts (16:9)
            </label>
          </div>
          <div>
            <span className="pref-label">AI ranking</span>
            <label className="check">
              <button type="button" className={`toggle ${llm ? "on" : ""}`} onClick={() => setLlm((v) => !v)} aria-pressed={llm} />
              {settings?.llm_ready ? "AI picks and titles the best clips" : "Needs an AI key (signals only for now)"}
            </label>
          </div>
        </div>
      )}
    </form>
  );
}
