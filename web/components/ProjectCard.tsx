"use client";

import Link from "next/link";
import { fileUrl, fmtAgo, fmtTime, Job, ProjectSummary } from "@/lib/api";
import { stageProgress } from "@/components/JobProgress";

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

/** A run in the library: its thumbnail, status and one line of metadata. */
export function ProjectCard({ p, job, onDelete }: { p: ProjectSummary; job?: Job; onDelete: () => void }) {
  const st = job
    ? { label: job.kind === "live" ? "LIVE" : "Working", cls: job.kind === "live" ? "live" : "accent" }
    : (STATUS[p.status] ?? { label: p.status, cls: "" });
  const prog = job && job.kind !== "live" ? stageProgress(job) : null;
  const ready = st.label === "Ready";
  return (
    <div className="card pcard">
      {!job && (
        <button className="del" title="Delete project" onClick={onDelete}>
          Delete
        </button>
      )}
      <Link href={`/project/?id=${encodeURIComponent(p.id)}`} style={{ textDecoration: "none" }}>
        <div className="thumb" style={p.thumbnail ? { backgroundImage: `url("${fileUrl(p.id, p.thumbnail, p.updated_at)}")` } : undefined}>
          {!p.thumbnail && (p.kind === "live" ? "◉" : "▶")}
          {!ready && <span className={`badge chip ${st.cls}`}>{st.label}</span>}
          {p.clip_count > 0 && !prog && (
            <span className="count">
              {p.clip_count} clip{p.clip_count === 1 ? "" : "s"}
            </span>
          )}
          {prog && (
            <div className="progress-overlay">
              <div className="row between">
                <b>{prog.label}…</b>
                {prog.pct != null && <span className="tabular">{Math.round(prog.pct)}%</span>}
              </div>
              <div className={`bar ${prog.pct == null ? "indet" : ""}`}>
                <i style={{ width: `${Math.max(4, prog.pct ?? 35)}%` }} />
              </div>
            </div>
          )}
        </div>
        <div className="body">
          <div className="ptitle">{p.title}</div>
          <div className="row tight tiny faint nowrap">
            <span>{fmtAgo(p.updated_at)}</span>
            <span>·</span>
            <span className="tabular">{fmtTime(p.duration)}</span>
            {p.uploader && (
              <>
                <span>·</span>
                <span className="ellipsis">{p.uploader}</span>
              </>
            )}
          </div>
        </div>
      </Link>
    </div>
  );
}
