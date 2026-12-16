"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { API, Job } from "./api";

/** Load data, reload on demand; `error` holds the last failure's message. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;
  const reload = useCallback(async () => {
    try {
      setData(await loadRef.current());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);
  useEffect(() => {
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, error, reload, setData };
}

/** The latest job list, pushed by the server (`/events`) with polling as a fallback. */
export function useJobs(enabled = true): Job[] {
  const [jobs, setJobs] = useState<Job[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let closed = false;
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setInterval> | null = null;
    const poll = async () => {
      try {
        const res = await fetch(`${API}/jobs`, { cache: "no-store" });
        if (res.ok && !closed) setJobs((await res.json()).jobs);
      } catch {
        /* server restarting */
      }
    };
    if (typeof EventSource !== "undefined") {
      es = new EventSource(`${API}/events`);
      es.addEventListener("jobs", (ev) => {
        if (!closed) setJobs(JSON.parse((ev as MessageEvent).data).jobs);
      });
    } else {
      poll();
      timer = setInterval(poll, 2000);
    }
    return () => {
      closed = true;
      es?.close();
      if (timer) clearInterval(timer);
    };
  }, [enabled]);
  return jobs;
}

export interface StageState {
  status: "running" | "done" | "skipped" | "failed";
  fraction: number | null;
  message: string;
}

export interface JobFeed {
  job: Job | null;
  stages: Record<string, StageState>;
  logs: { level: string; text: string; at: number }[];
  live: Record<string, unknown> | null;
  clipEvents: number;
}

/** Follow one job's events (stages, messages, live status) until it ends. */
export function useJobFeed(jobId: string | null, onEnd?: (job: Job) => void): JobFeed {
  const [feed, setFeed] = useState<JobFeed>({
    job: null,
    stages: {},
    logs: [],
    live: null,
    clipEvents: 0,
  });
  const onEndRef = useRef(onEnd);
  onEndRef.current = onEnd;
  useEffect(() => {
    setFeed({ job: null, stages: {}, logs: [], live: null, clipEvents: 0 });
    if (!jobId) return;
    const es = new EventSource(`${API}/jobs/${jobId}/events`);
    const update = (fn: (f: JobFeed) => JobFeed) => setFeed((f) => fn(f));
    es.addEventListener("progress", (ev) => {
      const e = JSON.parse((ev as MessageEvent).data);
      update((f) => {
        const stages = { ...f.stages };
        const prev = stages[e.stage];
        if (e.kind === "warning") {
          return {
            ...f,
            logs: [...f.logs, { level: "warning", text: `${e.stage}: ${e.message}`, at: Date.now() }],
          };
        }
        const status: StageState["status"] =
          e.kind === "finished" ? "done" : e.kind === "skipped" ? "skipped" : e.kind === "failed" ? "failed" : "running";
        stages[e.stage] = {
          status,
          fraction: e.fraction ?? prev?.fraction ?? null,
          message: e.message || (e.kind === "started" ? "" : prev?.message ?? ""),
        };
        return { ...f, stages };
      });
    });
    es.addEventListener("log", (ev) => {
      const e = JSON.parse((ev as MessageEvent).data);
      update((f) => ({ ...f, logs: [...f.logs.slice(-200), { level: e.level, text: e.text, at: Date.now() }] }));
    });
    es.addEventListener("live", (ev) => {
      const e = JSON.parse((ev as MessageEvent).data);
      update((f) => ({ ...f, live: e.session }));
    });
    es.addEventListener("clip", () => update((f) => ({ ...f, clipEvents: f.clipEvents + 1 })));
    es.addEventListener("end", (ev) => {
      const job = JSON.parse((ev as MessageEvent).data) as Job;
      update((f) => ({ ...f, job }));
      es.close();
      onEndRef.current?.(job);
    });
    return () => es.close();
  }, [jobId]);
  return feed;
}

/** Copy text to the clipboard; returns a function and the key last copied (for 1.4 s). */
export function useCopy(): [(text: string, key: string) => void, string | null] {
  const [copied, setCopied] = useState<string | null>(null);
  const copy = useCallback((text: string, key: string) => {
    const done = () => {
      setCopied(key);
      setTimeout(() => setCopied((k) => (k === key ? null : k)), 1400);
    };
    if (navigator.clipboard?.writeText) {
      navigator.clipboard.writeText(text).then(done, () => fallbackCopy(text) && done());
    } else if (fallbackCopy(text)) done();
  }, []);
  return [copy, copied];
}

function fallbackCopy(text: string): boolean {
  const a = document.createElement("textarea");
  a.value = text;
  a.style.position = "fixed";
  a.style.opacity = "0";
  document.body.appendChild(a);
  a.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  a.remove();
  return ok;
}
