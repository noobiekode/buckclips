"use client";

import { useEffect, useState } from "react";
import { Job, STAGE_LABELS, STAGE_ORDER, fmtTime } from "@/lib/api";
import { JobFeed } from "@/lib/hooks";

const KIND_LABELS: Record<string, string> = {
  run: "Finding clips",
  render: "Re-rendering",
  best_of: "Best of the stream",
  live: "Live session",
  clip: "Clip that!",
};

export function jobLabel(job: Job): string {
  return KIND_LABELS[job.kind] ?? job.kind;
}

/** Every stage of a run, live from the job's events. */
export function StageGrid({ feed, kind }: { feed: JobFeed; kind: string }) {
  const names =
    kind === "run" ? STAGE_ORDER : Object.keys(feed.stages).length ? Object.keys(feed.stages) : [];
  if (!names.length) return <div className="bar indet"><i /></div>;
  return (
    <div className="stages">
      {names.map((n) => {
        const s = feed.stages[n];
        const status: string = s?.status ?? "pending";
        return (
          <div key={n} className={`stage ${status}`}>
            <div className="name">
              {status === "done" ? "✓" : status === "skipped" ? "↺" : status === "failed" ? "✕" : status === "running" ? <span className="dot pulse" style={{ color: "var(--accent)" }} /> : <span className="faint">○</span>}
              {STAGE_LABELS[n] ?? n}
            </div>
            {status === "running" && (
              <div className={`bar ${s?.fraction == null ? "indet" : ""}`}>
                <i style={{ width: `${Math.max(3, (s?.fraction ?? 0.35) * 100)}%` }} />
              </div>
            )}
            <div className="msg">
              {status === "skipped" ? "cached" : status === "pending" ? "waiting" : status === "done" ? "done" : s?.message || ""}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function JobMeta({ job }: { job: Job }) {
  const [sample, setSample] = useState<{key: string; at: number; fraction: number}>();
  const key = job.id + ":" + job.progress?.stage;
  const fraction = job.progress?.fraction;
  useEffect(() => {
    if (fraction == null || job.status !== "running") setSample(undefined);
    else setSample(prev => prev?.key === key && prev.fraction <= fraction ? prev :
      { key, at: Date.now(), fraction });
  }, [key, fraction, job.status]);
  // Only extrapolate measured progress within one stage. Stages have very different costs.
  const seconds = sample ? (Date.now() - sample.at) / 1000 : 0;
  const eta = sample?.key === key && seconds >= 5 && fraction != null &&
    fraction < 1 && fraction - sample.fraction >= 0.03
    ? seconds * (1 - fraction) / (fraction - sample.fraction) : null;
  const start = job.started_at ? Date.parse(job.started_at) : null;
  const end = job.finished_at ? Date.parse(job.finished_at) : Date.now();
  return (
    <span className="faint small">
      {start ? `${fmtTime((end - start) / 1000)} elapsed` : "queued"}
      {eta !== null && job.status === "running" && <> · ~{fmtTime(Math.ceil(eta))} left in stage</>}
    </span>
  );
}

/** Where a job is, for progress bars: the current step and the overall share done. */
export function stageProgress(job: Job): { label: string; pct: number | null } {
  const p = job.progress ?? {};
  if (job.status === "queued") return { label: "Waiting in line", pct: null };
  if (!p.stage) return { label: "Starting", pct: null };
  const idx = STAGE_ORDER.indexOf(p.stage);
  const within = p.kind === "finished" ? 1 : (p.fraction ?? 0);
  const pct = idx >= 0 && job.kind === "run" ? ((idx + within) / STAGE_ORDER.length) * 100 : null;
  return { label: STAGE_LABELS[p.stage] ?? p.stage, pct };
}

/** What a job is working on, in words: the project, link or kind. */
export function jobTitle(job: Job): string {
  const src = job.params.source ?? job.params.url;
  if (typeof src === "string" && src) {
    if (/^https?:\/\//.test(src)) return src.replace(/^https?:\/\/(www\.)?/, "");
    // A file on this computer or an upload: its name, not the whole path.
    if (!src.startsWith("upload:")) return src.split(/[\\/]/).filter(Boolean).pop() ?? src;
  }
  return job.project ?? jobLabel(job);
}
