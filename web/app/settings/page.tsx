"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";

const ROLE_HELP: Record<string, string> = {
  bulk: "Scores every candidate moment (cheap, many calls)",
  rank: "Compares the best ones and picks the final clips",
  vision: "Looks at frames to reject menus, lobbies and BRB screens",
  package: "Writes titles, descriptions and hashtags",
};

export default function SettingsPage() {
  const { health, me } = useSession();
  if (health?.features.accounts) {
    return (
      <>
        <h1>Settings</h1>
        <h2>Account</h2>
        {me && (
          <div className="panel">
            <div className="checks">
              <div className="checkrow">
                <b>Email</b>
                <span />
                <span>{me.email}</span>
              </div>
              <div className="checkrow">
                <b>Plan</b>
                <span className="chip accent" style={{ textTransform: "capitalize" }}>{me.plan}</span>
                <span>
                  {me.usage.minutes_included >= 1e8 ? "Unlimited" : `${me.usage.minutes_included} minutes`} of video a month · videos up to{" "}
                  {me.usage.max_source_minutes} min · {me.usage.max_height}p
                </span>
              </div>
              <div className="checkrow">
                <b>This month</b>
                <span />
                <span>{me.usage.minutes_used.toFixed(1)} minutes used</span>
              </div>
            </div>
          </div>
        )}
        <h2>AI</h2>
        <div className="panel small dim">AI ranking, titles and transcription are included; you don&apos;t need your own keys.</div>
      </>
    );
  }
  return <LocalSettings />;
}

function LocalSettings() {
  const settings = useLoad(() => api.settings(), []);
  const doctor = useLoad(() => api.doctor(), []);
  const [refreshing, setRefreshing] = useState(false);
  const s = settings.data;

  return (
    <>
      <h1>Settings</h1>
      <p className="dim" style={{ marginTop: 0 }}>
        buckclips reads its settings from <code>buckclips.toml</code> and API keys from <code>.env</code> in the
        folder you start it from. Change them there and restart <code>buckclips serve</code>.
      </p>

      <h2>AI models</h2>
      {settings.error && <div className="notice bad">{settings.error}</div>}
      {s && (
        <div className="panel">
          {!s.llm_ready && (
            <div className="notice warn" style={{ marginBottom: 14 }}>
              <b>No AI key found.</b> Clips are still found from audio, video and chat, with simpler titles.
              <div className="small" style={{ marginTop: 6 }}>
                Add one line to <code>.env</code>, for example <code>ANTHROPIC_API_KEY=sk-ant-…</code> (or an
                OpenAI, Gemini, OpenRouter or Groq key with matching models in <code>buckclips.toml</code>), then
                restart. {s.keys_help}
              </div>
            </div>
          )}
          <div className="checks">
            {Object.entries(s.models).map(([role, info]) => (
              <div className="checkrow" key={role}>
                <b style={{ textTransform: "capitalize" }}>{role}</b>
                <span className={`chip ${info.ready ? "ok" : "warn"}`}>{info.ready ? "ready" : "no key"}</span>
                <div>
                  <code>{info.model}</code>
                  <div className="small faint">{ROLE_HELP[role]}</div>
                  {!info.ready && info.missing.length > 0 && (
                    <div className="small" style={{ color: "var(--warn)" }}>
                      Missing: {info.missing.join(", ")}
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
          <p className="small dim" style={{ marginBottom: 0 }}>
            Spend cap per run: <b>${s.cost.max_usd_per_run.toFixed(2)}</b>
            {s.cost.max_usd_per_run === 0 && " (no cap)"} · AI ranking {s.rank_enabled ? "on" : "off"}. Keys never
            leave this computer except to the provider you chose, and are never shown here.
          </p>
        </div>
      )}

      <h2>Output</h2>
      {s && (
        <div className="panel">
          <div className="checks">
            <div className="checkrow">
              <b>Resolution</b>
              <span />
              <span>
                up to {s.render.max_height}p, {s.render.quality} quality
              </span>
            </div>
            <div className="checkrow">
              <b>Shorts layout</b>
              <span />
              <span>{s.render.short_layout === "auto" ? "facecam on top when there is one, else follow the action" : s.render.short_layout}</span>
            </div>
            <div className="checkrow">
              <b>Captions</b>
              <span />
              <span>
                {s.captions.enabled ? `${s.captions.style} style, ${s.captions.script} script` : "off"}
              </span>
            </div>
            <div className="checkrow">
              <b>Transcription</b>
              <span />
              <span>
                {s.transcribe.backend}, language {s.transcribe.language}
              </span>
            </div>
            <div className="checkrow">
              <b>Live</b>
              <span />
              <span>
                “Clip that!” saves the last {s.live.manual_clip_s} s · OBS port {s.live.rtmp_port} · clips while
                live {s.live.clip_while_live ? "on" : "off"}
              </span>
            </div>
            <div className="checkrow">
              <b>Projects folder</b>
              <span />
              <code style={{ wordBreak: "break-all" }}>{s.workspace_root}</code>
            </div>
          </div>
        </div>
      )}

      <h2>
        This computer{" "}
        <button
          className="btn small ghost"
          disabled={refreshing}
          onClick={async () => {
            setRefreshing(true);
            try {
              doctor.setData(await api.doctor(true));
            } finally {
              setRefreshing(false);
            }
          }}
        >
          {refreshing ? "Checking…" : "Check again"}
        </button>
      </h2>
      <div className="panel">
        {!doctor.data && !doctor.error && <p className="dim">Checking FFmpeg, encoders and models…</p>}
        {doctor.error && <div className="notice bad">{doctor.error}</div>}
        {doctor.data && (
          <div className="checks">
            {doctor.data.checks.map((c) => (
              <div className="checkrow" key={c.name}>
                <b>{c.name}</b>
                <span className={`chip ${c.status === "ok" ? "ok" : c.status === "warn" ? "warn" : "bad"}`}>{c.status}</span>
                <div>
                  <div>{c.detail}</div>
                  {c.fix && (
                    <div className="small faint">
                      fix: <code>{c.fix}</code>
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  );
}
