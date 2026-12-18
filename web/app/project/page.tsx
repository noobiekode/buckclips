"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { api, Clip, fileUrl, fmtTime, Job, LiveClipItem, ProjectDetail, scoreOf, STAGE_LABELS } from "@/lib/api";
import { useCopy, useJobFeed, useJobs, useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { ClipCard } from "@/components/ClipCard";
import { HintText } from "@/components/HintText";
import { ClipEditor } from "@/components/ClipEditor";
import { JobMeta, StageGrid, jobLabel } from "@/components/JobProgress";
import { Toast, useToast } from "@/components/Toast";

export default function ProjectPage() {
  return (
    <Suspense fallback={<p className="dim">Loading…</p>}>
      <Project />
    </Suspense>
  );
}

function Project() {
  const id = useSearchParams()?.get("id") ?? "";
  const router = useRouter();
  const { data, error, reload } = useLoad(() => api.project(id), [id]);
  const settings = useLoad(() => api.settings(), []);
  const jobs = useJobs();
  const [toast, showToast] = useToast();
  const [editing, setEditing] = useState<{ clip: Clip; sub: string } | null>(null);

  const active = useMemo(
    () =>
      jobs.find((j) => j.project === id && (j.status === "running" || j.status === "queued")) ??
      jobs.find((j) => j.project?.startsWith(id + "/") && (j.status === "running" || j.status === "queued")) ??
      null,
    [jobs, id],
  );
  const onEnd = useCallback(
    (job: Job) => {
      reload();
      if (job.status === "done") showToast(`${jobLabel(job)}: done ✓`);
      else if (job.status === "failed") showToast(`${jobLabel(job)} failed: ${job.error ?? ""}`, true);
    },
    [reload, showToast],
  );
  const feed = useJobFeed(active?.id ?? null, onEnd);

  // Live sessions change all the time: refresh while one runs, and when clips arrive.
  useEffect(() => {
    if (!active || active.kind !== "live") return;
    const t = setInterval(reload, 5000);
    return () => clearInterval(t);
  }, [active, reload]);
  // A run that was just started: refresh until its first step has written the project.
  const pending = data?.pending ?? false;
  useEffect(() => {
    if (!pending) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [pending, reload]);
  const probed = feed.stages["ingest.probe"]?.status === "done";
  useEffect(() => {
    if (probed) reload();
  }, [probed, reload]);
  useEffect(() => {
    if (feed.clipEvents) reload();
  }, [feed.clipEvents, reload]);
  useEffect(() => {
    if (feed.stages.render?.status === "done" || feed.stages.package?.status === "done") reload();
  }, [feed.stages.render?.status, feed.stages.package?.status, reload]);
  // Each finished step refreshes the details (the Steps list was loaded once and went
  // stale while the job ran).
  const stepsDone = Object.values(feed.stages).filter((st) => st.status === "done" || st.status === "skipped").length;
  useEffect(() => {
    if (stepsDone > 0) reload();
  }, [stepsDone, reload]);

  if (!id) return <div className="notice bad">No project given.</div>;
  if (error && !data) return <div className="notice bad">{error}</div>;
  if (!data) return <p className="dim">Loading…</p>;

  const err = (m: string) => showToast(m, true);
  const rerenderAll = async (force = false) => {
    try {
      await api.render(id, { force });
      showToast("Rendering…");
    } catch (e) {
      err(e instanceof Error ? e.message : String(e));
    }
  };
  const rerun = async () => {
    if (!data.source) return;
    try {
      await api.run({ source: data.source });
      showToast("Running again (finished steps are reused)…");
    } catch (e) {
      err(e instanceof Error ? e.message : String(e));
    }
  };
  const remove = async () => {
    if (!window.confirm(`Delete “${data.title}” and all its clips? This can't be undone.`)) return;
    try {
      await api.deleteProject(id);
      router.push("/library/");
    } catch (e) {
      err(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <>
      <Header data={data} />
      {active && (
        <section className="panel" style={{ marginTop: 20 }}>
          <div className="row" style={{ marginBottom: 12 }}>
            <b className="grow">{active.status === "queued" ? "Waiting for another job to finish…" : `${jobLabel(active)}…`}</b>
            <JobMeta job={active} />
            {active.kind !== "live" && (
              <button className="btn small ghost" onClick={() => api.cancel(active.id)}>
                Cancel
              </button>
            )}
          </div>
          {active.kind !== "live" && <StageGrid feed={feed} kind={active.kind} />}
          {feed.logs.length > 0 && (
            <div className="log" style={{ marginTop: 12 }}>
              {feed.logs.slice(-30).map((l, i) => (
                <div key={i} className={l.level}>
                  {l.level === "warning" ? "⚠ " : "· "}
                  {l.text}
                </div>
              ))}
            </div>
          )}
        </section>
      )}
      {!active && <Problems data={data} onRerun={rerun} />}
      {data.live ? (
        <LiveView data={data} active={active?.kind === "live" ? active : null} feedLive={feed.live} onEdit={(clip, sub) => setEditing({ clip, sub })} onToast={showToast} onReload={reload} />
      ) : (
        <Clips data={data} busy={!!active} onEdit={(clip) => setEditing({ clip, sub: "" })} onRenderAll={rerenderAll} />
      )}
      <Details data={data} onRerun={rerun} onForceRender={() => rerenderAll(true)} onDelete={remove} busy={!!active} />
      {editing && (
        <ClipEditor
          project={id}
          clip={editing.clip}
          sub={editing.sub}
          sourceDuration={data.duration}
          hasFacecam={!!data.facecam?.found}
          defaultStyle={settings.data?.captions.style}
          safeZones={settings.data?.safe_zones}
          safeZone={settings.data?.captions.safe_zone}
          onClose={() => setEditing(null)}
          onSaved={(rendering) => {
            setEditing(null);
            showToast(rendering ? "Saved. Re-rendering this clip…" : "Saved.");
            reload();
          }}
          onError={err}
        />
      )}
      <Toast toast={toast} />
    </>
  );
}

function Header({ data }: { data: ProjectDetail }) {
  const src = data.source_info;
  const isUrl = data.source?.includes("://");
  return (
    <section>
      <div className="small dim" style={{ marginBottom: 10 }}>
        <Link href="/library/">← Library</Link>
      </div>
      <h1>{data.title}</h1>
      <div className="row small dim" style={{ marginTop: 6 }}>
        {data.kind === "live" && <span className="chip live">live session</span>}
        {src?.uploader && <span>{src.uploader}</span>}
        {data.duration != null && <span>{fmtTime(data.duration)}</span>}
        {src?.platform && (
          <span>
            {isUrl ? (
              <a href={data.source!} target="_blank" rel="noreferrer">
                {src.platform} ↗
              </a>
            ) : (
              src.platform
            )}
          </span>
        )}
        {src?.has_chat && <span className="chip">💬 chat</span>}
        {data.llm_ranked != null && <span className="chip">{data.llm_ranked ? "✦ AI-ranked" : "signal-ranked"}</span>}
        {data.facecam?.found && <span className="chip">facecam found</span>}
        {data.run_summary?.llm?.spent_usd != null && data.run_summary.llm.spent_usd > 0 && (
          <span className="chip">AI ${data.run_summary.llm.spent_usd.toFixed(3)}</span>
        )}
      </div>
    </section>
  );
}

/** Hint text with `code` spans shown as code (commands, settings, file names). */
function Problems({ data, onRerun }: { data: ProjectDetail; onRerun: () => void }) {
  const failed = data.stages.find((s) => s.status === "failed");
  // The fix for a failure travels with the job that hit it (jobs are newest first).
  const last = data.jobs?.[0];
  const hint = last?.status === "failed" ? last.hint : null;
  if (failed) {
    const cancelled = failed.error === "cancelled";
    return (
      <div className={`notice ${cancelled ? "warn" : "bad"}`} style={{ marginTop: 18 }}>
        <div className="row">
          <div className="grow">
            <b>
              {cancelled ? "Stopped" : "Failed"} at {STAGE_LABELS[failed.name] ?? failed.name}
            </b>
            {!cancelled && failed.error && (
              <div className="small" style={{ marginTop: 4 }}>
                {failed.error}
              </div>
            )}
            {!cancelled && hint && (
              <div className="small hint-fix">
                <b>How to fix: </b>
                <HintText text={hint} />
              </div>
            )}
          </div>
          {data.source && (
            <button className="btn small" onClick={onRerun}>
              {cancelled ? "Continue" : "Try again"}
            </button>
          )}
        </div>
      </div>
    );
  }
  if (data.status === "incomplete" && data.kind === "vod" && data.source) {
    return (
      <div className="notice warn" style={{ marginTop: 18 }}>
        <div className="row">
          <span className="grow">This project hasn&apos;t finished.</span>
          <button className="btn small" onClick={onRerun}>
            Continue
          </button>
        </div>
      </div>
    );
  }
  if (data.partial_reason) {
    return (
      <div className="notice warn small" style={{ marginTop: 18 }}>
        {data.partial_reason}
      </div>
    );
  }
  return null;
}

function Clips({ data, busy, onEdit, onRenderAll }: { data: ProjectDetail; busy: boolean; onEdit: (c: Clip) => void; onRenderAll: () => void }) {
  const [show, setShow] = useState<"all" | "short" | "long">("all");
  const [sort, setSort] = useState<"score" | "time">("score");
  const [copy, copied] = useCopy();
  const shorts = data.clips.filter((c) => c.format === "short_9x16");
  const longs = data.clips.filter((c) => c.format === "long_16x9");
  const missing = data.clips.filter((c) => c.missing).length;
  const order = (list: Clip[]) =>
    [...list].sort((a, b) => (sort === "score" ? (scoreOf(b) ?? 0) - (scoreOf(a) ?? 0) : (a.plan?.start ?? 0) - (b.plan?.start ?? 0)));
  if (!data.clips.length) {
    return busy ? null : (
      <div className="panel empty" style={{ marginTop: 24 }}>
        <div className="big">🔍</div>
        <b>No clips yet</b>
        {data.status === "done" ? "Nothing stood out enough to clip in this video." : "Clips appear here when the run finishes."}
      </div>
    );
  }
  const allText = data.clips.map((c) => `${c.title}\n${c.post_text}`).join("\n\n---\n\n");
  return (
    <>
      {busy && (
        <div className="notice small" style={{ marginTop: 18 }}>
          These are the clips from the last run; they&apos;re replaced when this run finishes.
        </div>
      )}
      {missing > 0 && !busy && (
        <div className="notice warn" style={{ marginTop: 18 }}>
          <div className="row">
            <span className="grow">
              {missing} clip video{missing > 1 ? "s are" : " is"} missing on disk.
            </span>
            <button className="btn small" disabled={busy} onClick={onRenderAll}>
              Render again
            </button>
          </div>
        </div>
      )}
      <div className="toolbar">
        <h2>Clips</h2>
        <div className="seg">
          <button className={show === "all" ? "on" : ""} onClick={() => setShow("all")}>
            All {data.clips.length}
          </button>
          <button className={show === "short" ? "on" : ""} onClick={() => setShow("short")}>
            Shorts {shorts.length}
          </button>
          {longs.length > 0 && (
            <button className={show === "long" ? "on" : ""} onClick={() => setShow("long")}>
              Long cuts {longs.length}
            </button>
          )}
        </div>
        <span className="grow" />
        <div className="seg">
          <button className={sort === "score" ? "on" : ""} onClick={() => setSort("score")}>
            Best first
          </button>
          <button className={sort === "time" ? "on" : ""} onClick={() => setSort("time")}>
            In order
          </button>
        </div>
        <button className={`btn small ${copied === "all" ? "done" : ""}`} onClick={() => copy(allText, "all")}>
          {copied === "all" ? "✓ Copied" : "Copy all text"}
        </button>
      </div>
      {show !== "long" && shorts.length > 0 && (
        <div className="grid shorts">
          {order(shorts).map((c) => (
            <ClipCard key={c.id} project={data.id} clip={c} onEdit={busy ? undefined : onEdit} onRender={busy ? undefined : onRenderAll} />
          ))}
        </div>
      )}
      {show !== "short" && longs.length > 0 && (
        <>
          {show === "all" && <h2>Long cuts</h2>}
          <div className="grid longs">
            {order(longs).map((c) => (
              <ClipCard key={c.id} project={data.id} clip={c} onEdit={busy ? undefined : onEdit} onRender={busy ? undefined : onRenderAll} />
            ))}
          </div>
        </>
      )}
    </>
  );
}

function LiveView({
  data,
  active,
  feedLive,
  onEdit,
  onToast,
  onReload,
}: {
  data: ProjectDetail;
  active: Job | null;
  feedLive: Record<string, unknown> | null;
  onEdit: (c: Clip, sub: string) => void;
  onToast: (m: string, bad?: boolean) => void;
  onReload: () => void;
}) {
  const live = data.live!;
  const s = (feedLive as unknown as typeof live.session) ?? live.session;
  const recording = ["starting", "recording", "reconnecting"].includes(s.status);
  const [clipping, setClipping] = useState(false);
  const run = useCallback(
    async (fn: () => Promise<unknown>, ok: string) => {
      try {
        await fn();
        onToast(ok);
        setTimeout(onReload, 1500);
      } catch (e) {
        onToast(e instanceof Error ? e.message : String(e), true);
      }
    },
    [onToast, onReload],
  );
  const clipThat = useCallback(async () => {
    setClipping(true);
    await run(() => api.clipThat(data.id), recording ? "✂ Clipping the last moments…" : "✂ Making a clip of the end of the recording…");
    setClipping(false);
  }, [run, data.id, recording]);
  // "C" is the "clip that!" hotkey while the page is open.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (e.key.toLowerCase() === "c" && !e.metaKey && !e.ctrlKey && !["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)) {
        clipThat();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [clipThat]);

  const groups: { title: string; kinds: string[] }[] = [
    { title: "Your clips", kinds: ["manual"] },
    { title: "AI picks", kinds: ["final"] },
    { title: "Drafts (from spikes)", kinds: ["draft"] },
  ];
  const subOf = (item: LiveClipItem) => item.live.project.replace(/\/?$/, "/");
  const rendering = live.clips.filter((c) => c.live.status === "rendering").length;
  return (
    <>
      <section className="panel" style={{ marginTop: 20 }}>
        <div className="row" style={{ alignItems: "center", gap: 24 }}>
          <div className="stats grow">
            <div className="stat">
              {recording ? (
                <span className="rec">
                  <span className="dot pulse" /> {s.status === "reconnecting" ? "RECONNECTING" : "REC"}
                </span>
              ) : (
                <span className="chip">{s.status}</span>
              )}
              <span>{s.end_reason ?? (s.mode === "rtmp" ? "from OBS" : s.platform)}</span>
            </div>
            <div className="stat">
              <b>{fmtTime(s.recorded_s)}</b>
              <span>recorded</span>
            </div>
            <div className="stat">
              <b>{s.chat_messages}</b>
              <span>chat messages</span>
            </div>
            <div className="stat">
              <b>{live.clips.filter((c) => c.live.status === "ready" || c.live.status === "confirmed").length}</b>
              <span>clips</span>
            </div>
            <div className="stat">
              <b>${live.spent_usd.toFixed(2)}</b>
              <span>AI spend</span>
            </div>
            {s.gaps.length > 0 && (
              <div className="stat">
                <b>{s.gaps.length}</b>
                <span>reconnects</span>
              </div>
            )}
          </div>
          <div className="row">
            <button className="btn primary clip-that" disabled={clipping} onClick={clipThat} title="Hotkey: C">
              ✂ Clip that!
            </button>
            {active && (
              <button className="btn danger" onClick={() => run(() => api.stopLive(data.id), "Stopping: reviewing the last stretch for clips…")}>
                ■ Stop
              </button>
            )}
            {!recording && !active && (
              <button className="btn" onClick={() => run(() => api.bestOf(data.id), "Making the best of the stream…")}>
                ★ Best of the stream
              </button>
            )}
          </div>
        </div>
        <p className="small dim" style={{ margin: "14px 0 0" }}>
          {recording && !active
            ? "This session is recorded by `buckclips live` in a terminal; “Clip that!” still works from here."
            : "Press C (or the button) to save the last moments as a clip. Drafts appear seconds after a chat or loudness spike; AI picks every few minutes."}
          {rendering > 0 && ` · ${rendering} clip(s) rendering…`}
        </p>
      </section>
      {live.best_of.length > 0 && (
        <>
          <h2>★ Best of the stream</h2>
          <div className="grid shorts">
            {live.best_of.map((c) => (
              <ClipCard key={c.id} project={data.id} clip={c} onEdit={(clip) => onEdit(clip, "live/projects/best/")} />
            ))}
          </div>
        </>
      )}
      {groups.map((g) => {
        const items = live.clips.filter((c) => g.kinds.includes(c.live.kind) && c.clip && c.live.status !== "failed");
        if (!items.length) return null;
        return (
          <div key={g.title}>
            <h2>
              {g.title} <span className="chip">{items.length}</span>
            </h2>
            <div className="grid shorts">
              {items.map((item) => (
                <div key={item.live.id} style={{ opacity: item.live.status === "dropped" ? 0.5 : 1 }}>
                  <ClipCard
                    project={data.id}
                    clip={item.clip!}
                    badge={
                      <span className={`chip ${item.live.status === "dropped" ? "" : item.live.kind === "manual" ? "accent" : ""}`}>
                        {item.live.kind === "draft" ? `${item.live.trigger} spike` : item.live.kind === "manual" ? "you clipped it" : "AI pick"}
                        {item.live.status !== "ready" ? ` · ${item.live.status}` : ""}
                      </span>
                    }
                    onEdit={(clip) => onEdit(clip, subOf(item))}
                  />
                </div>
              ))}
            </div>
          </div>
        );
      })}
      {!live.clips.length && (
        <div className="panel empty" style={{ marginTop: 24 }}>
          <div className="big">⏺</div>
          <b>No clips yet</b>
          Drafts appear seconds after a chat or loudness spike; AI picks every few minutes.
        </div>
      )}
    </>
  );
}

function Details({ data, onRerun, onForceRender, onDelete, busy }: { data: ProjectDetail; onRerun: () => void; onForceRender: () => void; onDelete: () => void; busy: boolean }) {
  const { health } = useSession();
  const cam = data.facecam;
  return (
    <>
      <h2>Details</h2>
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(320px, 1fr))" }}>
        <div className="panel">
          <h3>Steps</h3>
          {data.stages.length === 0 && <p className="dim small">Nothing has run yet.</p>}
          <div className="stack" style={{ gap: 6 }}>
            {data.stages.map((s) => (
              <div key={s.name} className="small">
                <div className="row">
                  <span className={`chip ${s.status === "done" ? "ok" : s.status === "failed" ? "bad" : s.status === "partial" ? "warn" : ""}`}>{s.status}</span>
                  <span className="grow">{STAGE_LABELS[s.name] ?? s.name}</span>
                  <span className="faint">{s.duration_s != null ? `${s.duration_s.toFixed(1)} s` : ""}</span>
                </div>
                {s.warnings.map((w, i) => (
                  <div key={i} className="faint" style={{ marginLeft: 8, marginTop: 2 }}>
                    ⚠ {w}
                  </div>
                ))}
              </div>
            ))}
          </div>
          <div className="row" style={{ marginTop: 14 }}>
            {data.kind === "vod" && data.source && (
              <button className="btn small" disabled={busy} onClick={onRerun}>
                Run again
              </button>
            )}
            {data.kind === "vod" && data.clips.length > 0 && (
              <button className="btn small" disabled={busy} onClick={onForceRender}>
                Re-render all
              </button>
            )}
            <span className="grow" />
            <button className="btn small danger" disabled={busy} onClick={onDelete}>
              Delete project
            </button>
          </div>
        </div>
        {cam && (
          <div className="panel">
            <h3>Facecam</h3>
            <p className="small dim" style={{ marginTop: 0 }}>
              {cam.found ? `Found (${cam.source}, confidence ${cam.confidence.toFixed(2)})` : `Not used: ${cam.reason}`}
            </p>
            {cam.debug_image && (
              <a href={fileUrl(data.id, cam.debug_image)} target="_blank" rel="noreferrer">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={fileUrl(data.id, cam.debug_image)} alt="Facecam check" style={{ width: "100%", borderRadius: 10 }} />
              </a>
            )}
          </div>
        )}
        <div className="panel">
          <h3>More</h3>
          <div className="stack small">
            {data.timeline && (
              <a href={fileUrl(data.id, data.timeline)} target="_blank" rel="noreferrer">
                Highlight timeline (every signal, second by second) ↗
              </a>
            )}
            {data.gallery && (
              <a href={fileUrl(data.id, data.gallery)} target="_blank" rel="noreferrer">
                Standalone gallery page ↗
              </a>
            )}
            {health?.features.local_paths && <span className="faint mono" style={{ wordBreak: "break-all" }}>{data.id}</span>}
            {data.notes.map((n, i) => (
              <span key={i} className="faint">
                {n}
              </span>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}
