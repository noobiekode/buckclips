"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api, CAPTION_STYLES, fmtAgo, PRESET_LABELS, RunOptions, Watch } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Icon } from "@/components/Icons";
import { HintText } from "@/components/HintText";
import { Toast, useToast } from "@/components/Toast";

const EVERY: [number, string][] = [
  [15, "Every 15 minutes"],
  [30, "Every 30 minutes"],
  [60, "Every hour"],
  [180, "Every 3 hours"],
  [720, "Twice a day"],
];

const LENGTHS: [NonNullable<RunOptions["clip_length"]>, string][] = [
  ["auto", "Auto length"],
  ["short", "Short (under 35 s)"],
  ["medium", "Medium (30–60 s)"],
  ["long", "Long (45–90 s)"],
];

function until(iso: string | null): string {
  if (!iso) return "";
  const s = (Date.parse(iso) - Date.now()) / 1000;
  if (s <= 60) return "in a minute";
  if (s < 3600) return `in ${Math.round(s / 60)} min`;
  return `in ${Math.round(s / 3600)} h`;
}

function everyLabel(min: number): string {
  return EVERY.find(([m]) => m === min)?.[1] ?? `Every ${min} minutes`;
}

/** Autopilot: watch channels and clip every new video while buckclips runs. */
export default function Autopilot() {
  const settings = useLoad(() => api.settings(), []);
  const s = settings.data;
  const watches = useLoad(() => api.watches(), []);
  const [toast, showToast] = useToast();
  const [url, setUrl] = useState("");
  const [preset, setPreset] = useState("default");
  const [length, setLength] = useState<NonNullable<RunOptions["clip_length"]>>("auto");
  const [style, setStyle] = useState("");
  const [every, setEvery] = useState(30);
  const [backfill, setBackfill] = useState(false);
  const [live, setLive] = useState(false);
  const { health } = useSession();
  const canLive = health?.features.live !== false;
  const liveCapable = (link: string) => /^https?:\/\/(www\.|m\.)?(youtube\.com\/(@|channel\/|c\/|user\/)|twitch\.tv\/)/i.test(link.trim());
  const [adding, setAdding] = useState(false);
  const [checking, setChecking] = useState<string | null>(null);
  const list = watches.data?.watches ?? [];

  useEffect(() => {
    if (s?.detect.preset) setPreset(s.detect.preset);
    if (s?.captions.style) setStyle((v) => v || s.captions.style);
  }, [s?.detect.preset, s?.captions.style]);

  // Keep "last checked" and new clips fresh while the page is open.
  useEffect(() => {
    const t = setInterval(watches.reload, 20000);
    return () => clearInterval(t);
  }, [watches.reload]);

  const add = async () => {
    if (!url.trim() || adding) return;
    setAdding(true);
    try {
      const w = await api.addWatch({
        url: url.trim(),
        every_min: every,
        backfill: backfill ? 1 : 0,
        live: canLive && live,
        options: { preset, clip_length: length, caption_style: style || null },
      });
      setUrl("");
      await watches.reload();
      if (w.last_error) showToast(`Added, but the first check failed: ${w.last_error}`, true);
      else if (w.history.length) showToast(`Watching ${w.name ?? "the channel"} · clipping its newest video now`);
      else showToast(`Watching ${w.name ?? "the channel"} · new videos will be clipped`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : String(e), true);
    } finally {
      setAdding(false);
    }
  };

  const checkNow = async (w: Watch) => {
    setChecking(w.id);
    try {
      const before = w.history.length;
      const after = await api.checkWatch(w.id);
      await watches.reload();
      const found = after.history.length - before;
      if (after.last_error) showToast(after.last_error, true);
      else showToast(found > 0 ? `Found ${found} new video${found > 1 ? "s" : ""} · clipping` : "No new videos yet");
    } catch (e) {
      showToast(e instanceof Error ? e.message : String(e), true);
    } finally {
      setChecking(null);
    }
  };

  const toggleLive = async (w: Watch) => {
    try {
      await api.updateWatch(w.id, { live: !w.live });
      await watches.reload();
      showToast(w.live ? "Live recording off" : "Live recording on: checks every 3 minutes");
    } catch (e) {
      showToast(e instanceof Error ? e.message : String(e), true);
    }
  };

  const toggle = async (w: Watch) => {
    try {
      await api.updateWatch(w.id, { enabled: !w.enabled });
      await watches.reload();
    } catch (e) {
      showToast(e instanceof Error ? e.message : String(e), true);
    }
  };

  const remove = async (w: Watch) => {
    if (!confirm(`Stop watching ${w.name ?? w.url}? Clips already made stay in your Library.`)) return;
    try {
      await api.deleteWatch(w.id);
      await watches.reload();
    } catch (e) {
      showToast(e instanceof Error ? e.message : String(e), true);
    }
  };

  return (
    <>
      <div className="page-head">
        <div className="grow">
          <div className="eyebrow">Studio</div>
          <h1>Autopilot</h1>
          <p className="desc">
            Add a channel and buckclips clips every new video it posts, with the settings you pick here. It checks while
            buckclips is running on this computer.
          </p>
        </div>
      </div>

      {s && !s.llm_ready && (
        <div className="notice warn row" style={{ marginBottom: 12 }}>
          <span className="grow">Without an AI key, Autopilot still clips, but signals alone pick the moments and titles are simpler.</span>
          <Link href="/settings/#keys" className="btn small">
            Add a key
          </Link>
        </div>
      )}

      <div className="panel">
        <div className="panel-head">
          <span className="icon-tile">
            <Icon.Autopilot />
          </span>
          <div className="grow">
            <h3>Watch a channel</h3>
            <p>A YouTube channel (uploads and past streams), a Twitch channel (past broadcasts) or a playlist.</p>
          </div>
        </div>
        <div className="row nowrap" style={{ gap: 10 }}>
          <input
            className="input grow"
            placeholder="https://www.youtube.com/@channel  or  https://www.twitch.tv/channel"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && add()}
            aria-label="Channel link"
          />
          <button className="btn primary" onClick={add} disabled={!url.trim() || adding}>
            {adding ? "Checking…" : "Start watching"}
          </button>
        </div>
        <div className="watch-opts">
          <label>
            <span className="pref-label">Stream type</span>
            <select className="input" value={preset} onChange={(e) => setPreset(e.target.value)}>
              {(s?.presets ?? ["default"]).map((p) => (
                <option key={p} value={p}>
                  {PRESET_LABELS[p] ?? p}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="pref-label">Clip length</span>
            <select className="input" value={length} onChange={(e) => setLength(e.target.value as typeof length)}>
              {LENGTHS.map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="pref-label">Captions</span>
            <select className="input" value={style} onChange={(e) => setStyle(e.target.value)}>
              {CAPTION_STYLES.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
              <option value="none">No captions</option>
            </select>
          </label>
          <label>
            <span className="pref-label">Check</span>
            <select className="input" value={every} onChange={(e) => setEvery(Number(e.target.value))}>
              {EVERY.map(([m, label]) => (
                <option key={m} value={m}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="setting-row tile" style={{ marginTop: 12 }}>
          <div className="grow">
            <b>Clip the newest video now</b>
            <span>Otherwise Autopilot starts with the next video the channel posts.</span>
          </div>
          <button className={`toggle ${backfill ? "on" : ""}`} role="switch" aria-checked={backfill} onClick={() => setBackfill((v) => !v)} />
        </div>
        {canLive && (
          <div className="setting-row tile">
            <div className="grow">
              <b>Record live streams too</b>
              <span>
                {url.trim() && !liveCapable(url)
                  ? "Works with YouTube and Twitch channel links."
                  : "When the channel goes live, buckclips starts a live session by itself and clips during the stream."}
              </span>
            </div>
            <button
              className={`toggle ${live ? "on" : ""}`}
              role="switch"
              aria-checked={live}
              aria-label="Record live streams too"
              disabled={!!url.trim() && !liveCapable(url)}
              onClick={() => setLive((v) => !v)}
            />
          </div>
        )}
      </div>

      <h2>Watching</h2>
      {watches.error && <div className="notice bad">{watches.error}</div>}
      {!watches.data && !watches.error && <div className="faint small">Loading…</div>}
      {watches.data && list.length === 0 && (
        <div className="empty panel">
          <b>No channels yet</b>
          <span className="faint small">Add one above. New videos show up in your Library as soon as they&apos;re clipped.</span>
        </div>
      )}
      <div className="stack" style={{ gap: 12 }}>
        {list.map((w) => (
          <div key={w.id} className={`panel watch ${w.enabled ? "" : "paused"}`}>
            <div className="row nowrap" style={{ gap: 12 }}>
              <div className="grow stack" style={{ gap: 4, minWidth: 0 }}>
                <div className="row nowrap" style={{ gap: 8 }}>
                  <b className="ellipsis">{w.name ?? w.url}</b>
                  {w.enabled ? (
                    w.last_error ? <span className="chip bad">Needs attention</span> : <span className="chip ok">On</span>
                  ) : (
                    <span className="chip">Paused</span>
                  )}
                  {w.enabled && w.live && <span className="chip live">Live on</span>}
                </div>
                <div className="small faint ellipsis">
                  <a href={w.url} target="_blank" rel="noreferrer" className="link">
                    {w.url}
                  </a>
                </div>
                <div className="small dim">
                  {PRESET_LABELS[w.options.preset ?? "default"] ?? w.options.preset} ·{" "}
                  {LENGTHS.find(([id]) => id === (w.options.clip_length ?? "auto"))?.[1]} ·{" "}
                  {w.options.caption_style === "none"
                    ? "no captions"
                    : `${CAPTION_STYLES.find((c) => c.id === w.options.caption_style)?.name ?? "default"} captions`}{" "}
                  · {everyLabel(w.every_min).toLowerCase()}
                </div>
              </div>
              <div className="row nowrap" style={{ gap: 6 }}>
                <button className="btn small" onClick={() => checkNow(w)} disabled={checking === w.id}>
                  {checking === w.id ? "Checking…" : "Check now"}
                </button>
                {canLive && liveCapable(w.url) && (
                  <button className="btn small ghost" onClick={() => toggleLive(w)} aria-pressed={w.live}>
                    {w.live ? "Live off" : "Live on"}
                  </button>
                )}
                <button className="btn small ghost" onClick={() => toggle(w)}>
                  {w.enabled ? "Pause" : "Resume"}
                </button>
                <button className="btn small ghost" onClick={() => remove(w)} aria-label={`Stop watching ${w.name ?? w.url}`}>
                  Remove
                </button>
              </div>
            </div>
            {w.last_error && (
              <div className="notice bad" style={{ marginTop: 12 }}>
                <b>{w.last_error}</b>
                {w.last_hint && (
                  <div className="hint-fix">
                    How to fix: <HintText text={w.last_hint} />
                  </div>
                )}
              </div>
            )}
            <div className="tiny faint" style={{ marginTop: 10 }}>
              {w.last_checked_at ? `Checked ${fmtAgo(w.last_checked_at)}` : "Not checked yet"}
              {w.enabled && w.next_check_at && ` · next check ${until(w.next_check_at)}`}
              {w.enabled && w.live && (w.live_checked_at ? ` · live checked ${fmtAgo(w.live_checked_at)}` : " · live check soon")}
            </div>
            {w.live && w.live_error && (
              <div className="notice warn" style={{ marginTop: 10 }}>
                <b>Live: </b>
                {w.live_error}
              </div>
            )}
            {w.history.length > 0 && (
              <ul className="watch-history">
                {w.history.slice(0, 5).map((h) => (
                  <li key={h.video_id + h.at}>
                    {h.kind === "live" && <span className="chip live">LIVE</span>}
                    <span className="ellipsis grow">{h.title}</span>
                    <span className="tiny faint">{fmtAgo(h.at)}</span>
                    {h.kind === "live" && (
                      <Link href="/live/" className="btn small ghost">
                        Watch
                      </Link>
                    )}
                    {h.project && (
                      <Link href={`/project/?id=${encodeURIComponent(h.project)}`} className="btn small ghost">
                        Open
                      </Link>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
      </div>
      <Toast toast={toast} />
    </>
  );
}
