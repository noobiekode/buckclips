"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, fmtAgo, Job } from "@/lib/api";
import { useJobs } from "@/lib/hooks";
import { Icon } from "@/components/Icons";
import { jobLabel, JobMeta, jobTitle, stageProgress } from "@/components/JobProgress";

type Filter = "all" | "done" | "failed";

function took(j: Job): string {
  if (!j.started_at || !j.finished_at) return "";
  const s = (Date.parse(j.finished_at) - Date.parse(j.started_at)) / 1000;
  if (s < 60) return `${Math.round(s)}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

export default function Jobs() {
  const router = useRouter();
  const jobs = useJobs();
  const [filter, setFilter] = useState<Filter>("all");
  const active = jobs.filter((j) => j.status === "running" || j.status === "queued");
  const previous = jobs
    .filter((j) => j.status !== "running" && j.status !== "queued")
    .filter((j) => filter === "all" || (filter === "done" ? j.status === "done" : j.status === "failed"));
  const open = (j: Job) => j.project && router.push(`/project/?id=${encodeURIComponent(j.project.split("/")[0])}`);

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <div className="eyebrow">Studio</div>
          <h1>Jobs</h1>
          <p className="desc">What buckclips is working on, and everything it ran before.</p>
        </div>
        <Link href="/" className="btn primary small">
          + New job
        </Link>
      </div>

      {active.length > 0 && (
        <>
          <h2>Active</h2>
          <div className="panel stack" style={{ gap: 14 }}>
            {active.map((j) => {
              const prog = stageProgress(j);
              return (
                <div key={j.id} className="row nowrap" style={{ gap: 14 }}>
                  <div className="grow stack" style={{ gap: 6 }}>
                    <div className="row nowrap">
                      <span className="chip accent">{j.status === "queued" ? "Queued" : jobLabel(j)}</span>
                      <b className="ellipsis grow" style={{ cursor: j.project ? "pointer" : undefined }} onClick={() => open(j)}>
                        {jobTitle(j)}
                      </b>
                      <JobMeta job={j} />
                    </div>
                    {j.kind !== "live" && (
                      <div className="row nowrap">
                        <div className={`bar grow ${prog.pct == null ? "indet" : ""}`}>
                          <i style={{ width: `${Math.max(3, prog.pct ?? 35)}%` }} />
                        </div>
                        <span className="tiny faint" style={{ minWidth: 150, textAlign: "right" }}>
                          {prog.label}
                          {prog.pct != null && ` · ${Math.round(prog.pct)}%`}
                        </span>
                      </div>
                    )}
                  </div>
                  {j.kind !== "live" && (
                    <button className="btn small ghost" onClick={() => api.cancel(j.id)}>
                      Cancel
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}

      <div className="toolbar">
        <h2 className="grow">Previous</h2>
        <div className="seg">
          {(["all", "done", "failed"] as Filter[]).map((f) => (
            <button key={f} className={filter === f ? "on" : ""} onClick={() => setFilter(f)}>
              {f === "all" ? "All" : f === "done" ? "Completed" : "Failed"}
            </button>
          ))}
        </div>
      </div>
      <div className="panel" style={{ padding: 6 }}>
        {previous.length === 0 ? (
          <div className="empty" style={{ padding: 32 }}>
            <div className="big">
              <Icon.Jobs />
            </div>
            <b>No jobs here yet</b>
            Runs you start show up here with how long they took.
          </div>
        ) : (
          <table className="jobs-table">
            <tbody>
              {previous.map((j) => (
                <tr key={j.id} className={j.project ? "link" : ""} onClick={() => open(j)}>
                  <td style={{ width: 18 }}>
                    <span
                      className="dot"
                      style={{ color: j.status === "done" ? "var(--ok)" : j.status === "failed" ? "var(--bad)" : "var(--ink-faint)" }}
                    />
                  </td>
                  <td style={{ maxWidth: 0, width: "100%" }}>
                    <div className="ellipsis">{jobTitle(j)}</div>
                    {j.status === "failed" && j.error && (
                      <div className="small" style={{ color: "var(--bad)", whiteSpace: "normal", overflowWrap: "anywhere" }}>
                        {j.error === "cancelled" ? "Stopped" : j.error}
                        {j.hint && <div className="dim">{j.hint}</div>}
                      </div>
                    )}
                  </td>
                  <td className="num">{jobLabel(j)}</td>
                  <td className="num">{took(j)}</td>
                  <td className="num">{fmtAgo(j.finished_at ?? j.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
