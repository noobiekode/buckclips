"use client";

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
  const start = job.started_at ? Date.parse(job.started_at) : null;
  const end = job.finished_at ? Date.parse(job.finished_at) : Date.now();
  return (
    <span className="faint small">
      {start ? `${fmtTime((end - start) / 1000)} elapsed` : "queued"}
    </span>
  );
}
