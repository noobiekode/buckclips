"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useCopy, useJobs, useLoad } from "@/lib/hooks";
import { Icon } from "@/components/Icons";
import { ProjectCard } from "@/components/ProjectCard";
import { Toast, useToast } from "@/components/Toast";

export default function Library() {
  const [toast, showToast] = useToast();
  const jobs = useJobs();
  const projects = useLoad(() => api.projects(), []);
  const [q, setQ] = useState("");

  const [filter, setFilter] = useState("all");
  const [sort, setSort] = useState("recent");
  const [copy, copied] = useCopy();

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
    return all.filter(p => {
      if (!(`${p.title} ${p.uploader ?? ""}`).toLowerCase().includes(needle)) return false;
      if (filter === "clips") return p.clip_count > 0;
      if (filter === "live") return p.kind === "live";
      if (filter === "failed") return p.status === "failed";
      return true;
    }).sort((a,b) => sort === "clips" ? b.clip_count - a.clip_count :
      sort === "title" ? a.title.localeCompare(b.title) : b.updated_at - a.updated_at);
  }, [projects.data, q, sort, filter]);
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
        <div className="library-tools row">
          <input className="input grow" aria-label="Search projects" placeholder="Search titles or creators" value={q} onChange={e => setQ(e.target.value)} />
          <select className="input" aria-label="Filter projects" value={filter} onChange={e => setFilter(e.target.value)}>
            <option value="all">All projects</option><option value="clips">With clips</option>
            <option value="live">Live sessions</option><option value="failed">Failed</option>
          </select>
          <select className="input" aria-label="Sort projects" value={sort} onChange={e => setSort(e.target.value)}>
            <option value="recent">Recently updated</option><option value="clips">Most clips</option><option value="title">Title A–Z</option>
          </select>
          <button className="btn small" disabled={!list.length} onClick={() => copy(list.map(p =>
            location.origin + "/project/?id=" + encodeURIComponent(p.id)).join("\n"), "links")}>
            {copied ? "Copied" : `Copy links (${list.length})`}
          </button>
          <a className="btn small" download="projects.json" href={"data:application/json;charset=utf-8," +
            encodeURIComponent(JSON.stringify(list.map(({id,title,clip_count,status}) => ({id,title,clip_count,status})), null, 2))}>Export list</a>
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
      {total > 0 && list.length === 0 && <p className="dim">No matching projects. <button className="btn small" onClick={() => { setFilter("all"); setQ(""); }}>Clear filters</button></p>}
      <Toast toast={toast} />
    </>
  );
}
