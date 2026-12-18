"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, fileUrl, fmtAgo, fmtTime, LANGUAGES } from "@/lib/api";
import { useJobs, useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Toast, useToast } from "@/components/Toast";

export default function LivePage() {
  const router = useRouter();
  const { health } = useSession();
  const settings = useLoad(() => api.settings(), []);
  const projects = useLoad(() => api.projects(), []);
  const jobs = useJobs();
  const [toast, showToast] = useToast();
  const [obs, setObs] = useState(false);
  const [url, setUrl] = useState("");
  const [chat, setChat] = useState("");
  const [minutes, setMinutes] = useState("");
  const [clips, setClips] = useState(true);
  const [language, setLanguage] = useState("");
  const [busy, setBusy] = useState(false);
  const running = jobs.find((j) => j.kind === "live" && (j.status === "running" || j.status === "queued"));
  const sessions = (projects.data?.projects ?? []).filter((p) => p.kind === "live");

  if (health && !health.features.live) {
    return (
      <div className="panel empty">
        <div className="big">◉</div>
        <b>Live clipping is coming to buckclips Cloud</b>
        It runs today in the free, open-source app on your own computer.
      </div>
    );
  }

  async function go(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      const job = await api.live({
        url: obs ? null : url.trim(),
        obs,
        chat: chat.trim() || null,
        minutes: minutes ? parseFloat(minutes) : null,
        no_clips: !clips,
        language: language || null,
      });
      showToast("Connecting to the stream…");
      // The session folder exists once the stream is found; follow the job until then.
      for (let i = 0; i < 90; i++) {
        await new Promise((r) => setTimeout(r, 1000));
        const j = await api.job(job.id);
        if (j.project) {
          router.push(`/project/?id=${encodeURIComponent(j.project)}`);
          return;
        }
        if (j.status === "failed") {
          showToast((j.error ?? "Couldn't start") + (j.hint ? ` (${j.hint})` : ""), true);
          return;
        }
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {running?.project && (
        <div className="notice ok" style={{ marginBottom: 18 }}>
          <div className="row">
            <span className="rec">
              <span className="dot pulse" /> LIVE
            </span>
            <span className="grow">A live session is running.</span>
            <Link className="btn small primary" href={`/project/?id=${encodeURIComponent(running.project)}`}>
              Open it
            </Link>
          </div>
        </div>
      )}
      <form className="create" onSubmit={go}>
        <h1>
          Clip <span className="gradient-text">while you stream</span>
        </h1>
        <p className="sub">
          buckclips records the stream and its chat, makes draft clips seconds after a hype spike, and has the AI pick the best
          moments every few minutes. Hit “Clip that!” (or press C) any time.
        </p>
        <div className="seg" style={{ marginBottom: 14 }}>
          <button type="button" className={!obs ? "on" : ""} onClick={() => setObs(false)}>
            A live link (YouTube, Twitch)
          </button>
          <button type="button" className={obs ? "on" : ""} onClick={() => setObs(true)}>
            From OBS on this computer
          </button>
        </div>
        <div className="drop">
          <span className="ico">◉</span>
          {obs ? (
            <input className="link" placeholder="Chat to follow (optional): your Twitch channel or YouTube live link" value={chat} onChange={(e) => setChat(e.target.value)} />
          ) : (
            <input className="link" placeholder="https://www.twitch.tv/yourchannel  ·  https://www.youtube.com/watch?v=… (live)" value={url} onChange={(e) => setUrl(e.target.value)} />
          )}
          <button className="btn live big" disabled={busy || !!running || (!obs && !url.trim())}>
            {busy ? "Connecting…" : "● Go live"}
          </button>
        </div>
        {obs && settings.data && (
          <p className="small dim" style={{ margin: "12px 0 0" }}>
            In OBS: Settings → Stream → Service <b>Custom</b>, Server <code>rtmp://127.0.0.1:{settings.data.live.rtmp_port}/live</code>, Stream Key{" "}
            <code>stream</code>. Then Start Streaming.
          </p>
        )}
        <div className="prefs">
          <div>
            <span className="pref-label">Stop after</span>
            <input className="input" inputMode="decimal" placeholder="When the stream ends (minutes)" value={minutes} onChange={(e) => setMinutes(e.target.value)} />
          </div>
          <div>
            <span className="pref-label">Spoken language</span>
            <select className="input" value={language} onChange={(e) => setLanguage(e.target.value)} aria-label="Spoken language">
              {LANGUAGES.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </div>
          <div>
            <span className="pref-label">Clips while live</span>
            <label className="check">
              <button type="button" className={`toggle ${clips ? "on" : ""}`} onClick={() => setClips((v) => !v)} aria-pressed={clips} />
              Make drafts and AI picks as it happens
            </label>
          </div>
        </div>
      </form>

      <h2>
        Sessions {sessions.length > 0 && <span className="chip">{sessions.length}</span>}
      </h2>
      {sessions.length === 0 && (
        <div className="panel empty">
          <b>No live sessions yet</b>
          Start one above while you&apos;re streaming.
        </div>
      )}
      <div className="grid projects">
        {sessions.map((p) => (
          <Link key={p.id} href={`/project/?id=${encodeURIComponent(p.id)}`} className="card pcard">
            <div className="thumb" style={p.thumbnail ? { backgroundImage: `url("${fileUrl(p.id, p.thumbnail)}")` } : undefined}>
              {!p.thumbnail && "◉"}
              <span className={`badge chip ${p.status === "live" ? "live" : ""}`}>{p.status === "live" ? "LIVE" : "ended"}</span>
              {p.clip_count > 0 && <span className="count">{p.clip_count} clips</span>}
            </div>
            <div className="body">
              <div className="ptitle">{p.title}</div>
              <div className="row tight small dim">
                <span>{fmtTime(p.duration)} recorded</span>
                <span className="grow" />
                <span className="faint">{fmtAgo(p.updated_at)}</span>
              </div>
            </div>
          </Link>
        ))}
      </div>
      <Toast toast={toast} />
    </>
  );
}
