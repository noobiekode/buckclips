"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useJobs, useLoad } from "@/lib/hooks";
import { Icon } from "@/components/Icons";
import { ProjectCard } from "@/components/ProjectCard";
import { Toast, useToast } from "@/components/Toast";

export default function Library() {
  const [toast, showToast] = useToast();
  const jobs = useJobs();
  const projects = useLoad(() => api.projects(), []);
  const [q, setQ] = useState("");

  // Refresh when a job starts or finishes.
  const seen = useRef("");
  useEffect(() => {
    const key = jobs.map((j) => `${j.id}:${j.status}:${j.project}`).join(",");
    if (key !== seen.current) {
      seen.current = key;
      projects.reload();
    }
  }, [jobs, projects]);

  const active = jobs.filter((j) => j.status === "running" || j.status === "queued");
  const list = useMemo(() => {
    const all = projects.data?.projects ?? [];
    const needle = q.trim().toLowerCase();
    return needle ? all.filter((p) => `${p.title} ${p.uploader ?? ""}`.toLowerCase().includes(needle)) : all;
  }, [projects.data, q]);
  const total = projects.data?.projects.length ?? 0;
  const clips = (projects.data?.projects ?? []).reduce((n, p) => n + p.clip_count, 0);

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <div className="eyebrow">Studio</div>
          <h1>Library</h1>
          <p className="desc">
            {total} run{total === 1 ? "" : "s"} · {clips} clip{clips === 1 ? "" : "s"}
          </p>
        </div>
        <Link href="/jobs/" className="btn ghost small">
          Jobs
        </Link>
        <Link href="/" className="btn primary small">
          New clips
        </Link>
      </div>
      {total > 0 && (
        <div className="drop" style={{ maxWidth: 360, marginBottom: 16, padding: 2 }}>
          <span className="ico">
            <Icon.Search />
          </span>
          <input className="link" placeholder="Search by video title" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      )}
      {projects.error && <div className="notice bad">Can&apos;t reach the buckclips server: {projects.error}</div>}
      {projects.data && total === 0 && (
        <div className="panel empty">
          <div className="big">
            <Icon.Film />
          </div>
          <b>No clips yet</b>
          Add a long video and buckclips finds the moments worth posting.
          <div style={{ marginTop: 14 }}>
            <Link href="/" className="btn primary">
              Create clips
            </Link>
          </div>
        </div>
      )}
      <div className="grid projects">
        {list.map((p) => (
          <ProjectCard
            key={p.id}
            p={p}
            job={active.find((j) => j.project === p.id)}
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
      {total > 0 && list.length === 0 && <p className="dim">Nothing matches “{q}”.</p>}
      <Toast toast={toast} />
    </>
  );
}
