"use client";

import { useEffect, useState } from "react";
import { AgentTest, AlertChannel, AlertsView, api, Check, LocalModels, LocalTest, ProviderKey, SettingsView } from "@/lib/api";
import { useCopy, useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Icon } from "@/components/Icons";
import { Toast, useToast } from "@/components/Toast";
import { SAFE_ZONE_OPTIONS, SafeZoneId, SafeZonePicker } from "@/components/SafeZones";

const ROLES: { id: "bulk" | "rank" | "vision" | "package"; help: string }[] = [
  { id: "bulk", help: "Scores every candidate moment (cheap, many calls)" },
  { id: "rank", help: "Compares the best ones and picks the final clips" },
  { id: "vision", help: "Looks at frames to reject menus, lobbies and BRB screens" },
  { id: "package", help: "Writes titles, descriptions and hashtags" },
];

const SUGGESTED_MODELS = [
  "anthropic/claude-haiku-5-5",
  "anthropic/claude-sonnet-5-5",
  "anthropic/claude-opus-5-5",
  "gemini/gemini-flash-latest",
  "gemini/gemini-flash-lite-latest",
  "gemini/gemini-pro-latest",
  "openrouter/anthropic/claude-sonnet-5-5",
];

const KEY_HINTS: Record<string, string> = {
  anthropic: "sk-ant-…",
  gemini: "AIza…",
  openai: "sk-…",
  openrouter: "sk-or-v1-…",
};

export default function SettingsPage() {
  const { health, me } = useSession();
  if (health?.features.accounts) {
    return (
      <div style={{ maxWidth: 880, margin: "0 auto" }}>
        <PageHead />
        <div className="panel">
          <div className="panel-head">
            <span className="icon-tile">
              <Icon.Info />
            </span>
            <div className="grow">
              <h3>Account</h3>
              <p>Your plan and what it includes.</p>
            </div>
          </div>
          {me && (
            <div className="checks">
              <div className="checkrow">
                <b>Email</b>
                <span />
                <span>{me.email}</span>
              </div>
              <div className="checkrow">
                <b>Plan</b>
                <span className="chip accent" style={{ textTransform: "capitalize" }}>
                  {me.plan}
                </span>
                <span>
                  {me.usage.minutes_included >= 1e8 ? "Unlimited" : `${me.usage.minutes_included} minutes`} of video a month ·
                  videos up to {me.usage.max_source_minutes} min · {me.usage.max_height}p
                </span>
              </div>
              <div className="checkrow">
                <b>This month</b>
                <span />
                <span>{me.usage.minutes_used.toFixed(1)} minutes used</span>
              </div>
            </div>
          )}
        </div>
        <div className="panel small dim" style={{ marginTop: 14 }}>
          AI ranking, titles and transcription are included; you don&apos;t need your own keys.
        </div>
      </div>
    );
  }
  return <LocalSettings />;
}

function PageHead() {
  return (
    <div className="page-head">
      <div className="grow">
        <div className="eyebrow">Preferences</div>
        <h1>Settings</h1>
        <p className="desc">Everything runs on this computer. Keys are kept in your system keychain.</p>
      </div>
    </div>
  );
}

function LocalSettings() {
  const settings = useLoad(() => api.settings(), []);
  const doctor = useLoad(() => api.doctor(), []);
  const [toast, showToast] = useToast();
  const s = settings.data;
  const checks = doctor.data?.checks ?? [];
  const ffmpeg = checks.filter((c) => /ffmpeg|libass|encoder/i.test(c.name));
  const ffmpegOk = ffmpeg.length > 0 && ffmpeg.every((c) => c.status === "ok");
  const systemOk = doctor.data ? !checks.some((c) => c.status === "fail") : null;

  const nav: [string, string, string | null][] = [
    ["#keys", "API keys", s ? (s.llm_ready ? "var(--ok)" : "var(--warn)") : null],
    ["#local-ai", "Free local AI", s ? (Object.values(s.models).every((m) => m.local) ? "var(--ok)" : null) : null],
    ["#models", "AI models", null],
    ["#captions", "Captions on shorts", null],
    ["#alerts", "Alerts", null],
    ["#agents", "AI agents (MCP)", null],
    ["#output", "Output", null],
    ["#system", "System check", systemOk == null ? null : systemOk ? "var(--ok)" : "var(--bad)"],
    ["#about", "About", null],
  ];

  return (
    <div style={{ maxWidth: 980, margin: "0 auto" }}>
      <PageHead />
      <div className="settings-layout">
        <nav className="settings-nav">
          {nav.map(([href, label, dot]) => (
            <a key={href} href={href}>
              {label}
              {dot && <span className="dot" style={{ color: dot }} />}
            </a>
          ))}
        </nav>
        <div className="settings-body">
          {settings.error && <div className="notice bad">{settings.error}</div>}
          {s && (
            <div className="panel">
              <div className="panel-head" style={{ marginBottom: 0 }}>
                <span className={`icon-tile ${s.llm_ready && systemOk !== false ? "ok" : "warn"}`}>
                  <Icon.Check />
                </span>
                <div className="grow">
                  <h3>{s.llm_ready ? "Ready to clip" : "Almost ready"}</h3>
                  <p>
                    {s.llm_ready
                      ? "buckclips runs on this computer. Your AI provider picks and titles the clips."
                      : "Add an AI key below for smarter picks and titles. Clipping works without one, from signals alone."}
                  </p>
                </div>
              </div>
              <div className="ready-grid">
                <ReadyTile
                  ok={s.llm_ready}
                  title="AI provider"
                  detail={s.llm_ready ? (s.models.rank.local ? "Local, free" : s.models.rank.model.split("/")[0]) : s.models.rank.local ? "Local model not running" : "No key yet"}
                />
                <ReadyTile ok={doctor.data ? ffmpegOk : null} title="FFmpeg & captions" detail={doctor.data ? (ffmpegOk ? "Ready" : "Needs a look") : "Checking…"} />
                <ReadyTile ok={true} title="Transcription" detail={`${s.transcribe.backend}, on this computer`} />
              </div>
            </div>
          )}
          {s && <KeysPanel settings={s} onSaved={settings.reload} onToast={showToast} />}
          {s && s.local_ai && <LocalAIPanel settings={s} onSaved={settings.reload} onToast={showToast} />}
          {s && <ModelsPanel settings={s} onSaved={settings.reload} onToast={showToast} />}
          {s && <SafeZonePanel settings={s} onSaved={settings.reload} onToast={showToast} />}
          {s && <AlertsPanel onToast={showToast} />}
          {s && <AgentsPanel />}
          {s && <OutputPanel s={s} />}
          <SystemPanel checks={doctor.data?.checks ?? null} error={doctor.error} onRefresh={async () => doctor.setData(await api.doctor(true))} />
          <div className="panel" id="about">
            <div className="panel-head" style={{ marginBottom: 0 }}>
              <span className="icon-tile">
                <Icon.Info />
              </span>
              <div className="grow">
                <h3>About</h3>
                <p>
                  buckclips is open source (MIT). Rendering, transcription and your files stay on this computer; only the text
                  and frames the AI needs go to the provider you chose, billed to your own key.
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>
      <Toast toast={toast} />
    </div>
  );
}

function ReadyTile({ ok, title, detail }: { ok: boolean | null; title: string; detail: string }) {
  return (
    <div className="tile">
      <b>
        <span className="dot" style={{ color: ok == null ? "var(--ink-faint)" : ok ? "var(--ok)" : "var(--warn)" }} />
        {title}
      </b>
      <span>{detail}</span>
    </div>
  );
}

function KeysPanel({ settings, onSaved, onToast }: { settings: SettingsView; onSaved: () => void; onToast: (m: string, bad?: boolean) => void }) {
  const keys = settings.keys ?? [];
  return (
    <div className="panel" id="keys">
      <div className="panel-head">
        <span className="icon-tile accent">
          <Icon.Key />
        </span>
        <div className="grow">
          <h3>API keys</h3>
          <p>
            {settings.keychain
              ? "Saved in your system keychain (Keychain on macOS), never in a file. buckclips has no account and no server of its own."
              : "No system keychain here (Docker or a headless server): set keys as environment variables, e.g. GEMINI_API_KEY."}
          </p>
        </div>
      </div>
      {keys.map((k) => (
        <KeyRow key={k.id} k={k} enabled={settings.keychain} onSaved={onSaved} onToast={onToast} />
      ))}
    </div>
  );
}

function KeyRow({ k, enabled, onSaved, onToast }: { k: ProviderKey; enabled: boolean; onSaved: () => void; onToast: (m: string, bad?: boolean) => void }) {
  const [value, setValue] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);

  async function save() {
    if (!value.trim()) return;
    setBusy(true);
    try {
      await api.saveKey(k.id, value);
      setValue("");
      onToast(`${k.name} key saved`);
      onSaved();
    } catch (e) {
      onToast(e instanceof Error ? e.message : String(e), true);
    } finally {
      setBusy(false);
    }
  }
  async function remove() {
    if (!window.confirm(`Remove the saved ${k.name} key from this computer's keychain?`)) return;
    try {
      await api.deleteKey(k.id);
      onToast(`${k.name} key removed`);
      onSaved();
    } catch (e) {
      onToast(e instanceof Error ? e.message : String(e), true);
    }
  }

  return (
    <div className="key-row">
      <div className="head">
        <b>{k.name}</b>
        {k.set ? (
          <span className="chip ok">{k.source === "environment" ? "from environment" : "saved"}</span>
        ) : (
          <span className="chip">not set</span>
        )}
        <span className="grow" />
        {k.source === "keychain" && (
          <button className="btn ghost small" onClick={remove}>
            Remove
          </button>
        )}
        <a href={k.url} target="_blank" rel="noreferrer">
          Get a key ↗
        </a>
      </div>
      <div className="row nowrap">
        <div className="drop grow" style={{ padding: 2 }}>
          <span className="ico">
            <Icon.Key />
          </span>
          <input
            className="link mono"
            type={show ? "text" : "password"}
            autoComplete="off"
            spellCheck={false}
            disabled={!enabled || busy}
            placeholder={k.set ? `•••• ${k.hint ?? ""}   paste a new key to replace it` : `Paste your key (${KEY_HINTS[k.id] ?? "…"})`}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && save()}
          />
          <button className="btn ghost icon small" aria-label={show ? "Hide key" : "Show key"} onClick={() => setShow((v) => !v)}>
            <Icon.Eye />
          </button>
        </div>
        <button className="btn primary" disabled={!enabled || busy || !value.trim()} onClick={save}>
          {busy ? "Saving…" : "Save"}
        </button>
      </div>
      <div className="hint">
        Read as <code>{k.env}</code>
        {k.source === "environment" && " from your environment or .env, which wins over a saved key"}.
      </div>
    </div>
  );
}

function ModelsPanel({ settings, onSaved, onToast }: { settings: SettingsView; onSaved: () => void; onToast: (m: string, bad?: boolean) => void }) {
  const [models, setModels] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setModels(Object.fromEntries(Object.entries(settings.models).map(([r, i]) => [r, i.model])));
  }, [settings.models]);
  const presets = (settings.keys ?? []).filter((k) => k.preset);
  const current = presets.find((p) => ROLES.every((r) => p.preset?.[r.id] === settings.models[r.id]?.model));
  const dirty = ROLES.some((r) => models[r.id] && models[r.id] !== settings.models[r.id]?.model);

  async function save(body: Parameters<typeof api.saveModels>[0], label: string) {
    setBusy(true);
    try {
      await api.saveModels(body);
      onToast(label);
      onSaved();
    } catch (e) {
      onToast(e instanceof Error ? e.message : String(e), true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="panel" id="models">
      <div className="panel-head">
        <span className="icon-tile">
          <Icon.Spark />
        </span>
        <div className="grow">
          <h3>AI models</h3>
          <p>Pick a provider, or set the model for each job. Saved to your buckclips config file.</p>
        </div>
      </div>
      <span className="pref-label">Provider</span>
      <div className="options" style={{ marginBottom: 16 }}>
        {presets.map((p) => (
          <button
            key={p.id}
            className={`tile hover option ${current?.id === p.id ? "on" : ""}`}
            disabled={busy}
            onClick={() => save({ preset: p.id }, `Using ${p.name}`)}
          >
            <b>{p.name}</b>
            <span>{p.set ? "Key saved" : "Needs a key"}</span>
          </button>
        ))}
      </div>
      <span className="pref-label">Per job</span>
      <datalist id="model-suggestions">
        {SUGGESTED_MODELS.map((m) => (
          <option key={m} value={m} />
        ))}
      </datalist>
      <div className="stack" style={{ gap: 10 }}>
        {ROLES.map((r) => {
          const info = settings.models[r.id];
          return (
            <div key={r.id} className="setting-row tile">
              <div className="grow">
                <b style={{ textTransform: "capitalize" }}>
                  {r.id}{" "}
                  {info && (
                    <span className={`chip ${info.ready ? "ok" : "warn"}`} style={{ marginLeft: 6 }}>
                      {info.ready ? "ready" : `needs ${info.missing.join(", ") || "a key"}`}
                    </span>
                  )}
                </b>
                <span>{r.help}</span>
              </div>
              <input
                className="input mono"
                style={{ width: 280 }}
                list="model-suggestions"
                value={models[r.id] ?? ""}
                onChange={(e) => setModels((m) => ({ ...m, [r.id]: e.target.value }))}
              />
            </div>
          );
        })}
      </div>
      <div className="row" style={{ marginTop: 14 }}>
        <span className="grow small faint">
          {perHour(settings.cost_per_hour_usd)} Spend cap ${settings.cost.max_usd_per_run.toFixed(2)} a run
          {settings.cost.max_usd_per_run === 0 && " (no cap)"}. Model names follow LiteLLM: <code>provider/model</code>.
        </span>
        <button
          className="btn primary small"
          disabled={!dirty || busy}
          onClick={() =>
            save(Object.fromEntries(ROLES.filter((r) => models[r.id] !== settings.models[r.id]?.model).map((r) => [r.id, models[r.id]])), "Models saved")
          }
        >
          Save models
        </button>
      </div>
    </div>
  );
}

function perHour(usd: number | undefined): string {
  if (usd == null) return "";
  if (usd === 0) return "Free: every model runs on this computer.";
  return `About $${usd < 0.1 ? usd.toFixed(3) : usd.toFixed(2)} an hour of video at most.`;
}

const LOCAL_SERVERS: { id: "ollama" | "lmstudio" | "other"; name: string; kind: "ollama" | "openai"; prefix: string; base: string }[] = [
  { id: "ollama", name: "Ollama", kind: "ollama", prefix: "ollama_chat/", base: "http://localhost:11434" },
  { id: "lmstudio", name: "LM Studio", kind: "openai", prefix: "lm_studio/", base: "http://localhost:1234/v1" },
  { id: "other", name: "Other (OpenAI-compatible)", kind: "openai", prefix: "hosted_vllm/", base: "http://localhost:8000/v1" },
];

function LocalAIPanel({ settings, onSaved, onToast }: { settings: SettingsView; onSaved: () => void; onToast: (m: string, bad?: boolean) => void }) {
  const current = settings.models.rank?.model ?? "";
  const startServer = LOCAL_SERVERS.find((x) => current.startsWith(x.prefix)) ?? LOCAL_SERVERS[0];
  const [server, setServer] = useState(startServer);
  // A saved address belongs to one kind of server: show it only for that kind.
  const saved = settings.local_ai;
  const [base, setBase] = useState(saved && (!saved.api_base_kind || saved.api_base_kind === startServer.kind) ? saved.api_base : "");
  const [found, setFound] = useState<LocalModels | null>(null);
  const [looking, setLooking] = useState(false);
  const [text, setText] = useState("");
  const [vision, setVision] = useState("");
  const [test, setTest] = useState<LocalTest | null>(null);
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const allLocal = Object.values(settings.models).every((m) => m.local);
  // Ollama has a usual address the server knows. LM Studio and other servers share a kind,
  // so each sends its own address and never picks up one saved for the other.
  const addressFor = (srv: typeof server, address: string) => address.trim() || (srv.kind === "openai" ? srv.base : "");

  async function look(srv = server, address = base) {
    setLooking(true);
    setTest(null);
    try {
      const r = await api.localModels(srv.kind, addressFor(srv, address));
      // A model list carries the server's own prefix ("ollama_chat/" or "lm_studio/"); "other" servers use hosted_vllm/.
      const models = r.models.map((m) => ({ ...m, id: srv.prefix + m.name }));
      setFound({ ...r, models });
      const textModels = models.filter((m) => !m.vision);
      const pick = (want: string, list: typeof models) => list.find((m) => m.id === want)?.id ?? list[0]?.id ?? "";
      setText(pick(settings.models.rank?.model ?? "", textModels.length ? textModels : models));
      setVision(pick(settings.models.vision?.model ?? "", models.filter((m) => m.vision)));
    } catch (e) {
      setFound({ base: address, running: false, problem: e instanceof Error ? e.message : String(e), models: [] });
    } finally {
      setLooking(false);
    }
  }

  useEffect(() => {
    void look();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function runTest() {
    setTesting(true);
    setTest(null);
    try {
      setTest(await api.localTest(text, addressFor(server, base)));
    } catch (e) {
      setTest({ ok: false, seconds: 0, error: e instanceof Error ? e.message : String(e) });
    } finally {
      setTesting(false);
    }
  }

  async function use() {
    setBusy(true);
    try {
      await api.saveModels({ bulk: text, rank: text, package: text, ...(vision ? { vision } : {}), api_base: addressFor(server, base), api_base_kind: server.kind });
      onToast(vision ? "Using free local AI" : "Using local AI (frame review still uses your previous model)");
      onSaved();
    } catch (e) {
      onToast(e instanceof Error ? e.message : String(e), true);
    } finally {
      setBusy(false);
    }
  }

  const models = found?.models ?? [];
  const visionModels = models.filter((m) => m.vision);
  const label = (m: { name: string; size_gb: number | null }) => `${m.name}${m.size_gb ? ` · ${m.size_gb} GB` : ""}`;

  return (
    <div className="panel" id="local-ai">
      <div className="panel-head">
        <span className={`icon-tile ${allLocal ? "ok" : ""}`}>
          <Icon.Cpu />
        </span>
        <div className="grow">
          <h3>Free local AI</h3>
          <p>
            Pick and title clips with a model on this computer: no key, no cost, and nothing leaves your machine. Slower than the
            hosted models, and small models pick clips less well.
          </p>
        </div>
        {allLocal && <span className="chip ok">In use</span>}
      </div>

      <span className="pref-label">Model server</span>
      <div className="options" style={{ marginBottom: 12 }}>
        {LOCAL_SERVERS.map((x) => (
          <button
            key={x.id}
            className={`tile hover option ${server.id === x.id ? "on" : ""}`}
            onClick={() => {
              setServer(x);
              setBase("");
              void look(x, "");
            }}
          >
            <b>{x.name}</b>
            <span className="mono tiny">{x.base.replace("http://", "")}</span>
          </button>
        ))}
      </div>
      <div className="row nowrap" style={{ gap: 8, marginBottom: 12 }}>
        <input
          className="input mono grow"
          placeholder={`${server.base} (usual address)`}
          value={base}
          onChange={(e) => setBase(e.target.value)}
          aria-label="Server address"
        />
        <button className="btn small" disabled={looking} onClick={() => look()}>
          {looking ? "Looking…" : "Find models"}
        </button>
      </div>

      {found && !found.running && (
        <div className="notice warn">
          <b>{server.name} isn&apos;t running.</b> {found.problem}{" "}
          {server.id !== "other" && "Start it, or type its address if it runs elsewhere."}
          {server.id === "ollama" && (
            <div className="small" style={{ marginTop: 6 }}>
              Install it from <a href="https://ollama.com/download" target="_blank" rel="noreferrer">ollama.com</a>, then get a
              model for text and one that can see pictures: <code>ollama pull qwen3:8b</code> and <code>ollama pull gemma3:4b</code>.
            </div>
          )}
        </div>
      )}
      {found?.running && models.length === 0 && (
        <div className="notice warn">
          {server.name} is running but has no models yet.
          {server.id === "ollama" && (
            <>
              {" "}Get one with <code>ollama pull qwen3:8b</code> (text) and <code>ollama pull gemma3:4b</code> (can see pictures).
            </>
          )}
        </div>
      )}

      {models.length > 0 && (
        <div className="stack" style={{ gap: 10 }}>
          <div className="setting-row tile">
            <div className="grow">
              <b>Text model</b>
              <span>Scores moments, picks the final clips, writes titles</span>
            </div>
            <select className="input" style={{ width: 280 }} value={text} onChange={(e) => setText(e.target.value)}>
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {label(m)}
                </option>
              ))}
            </select>
          </div>
          <div className="setting-row tile">
            <div className="grow">
              <b>Vision model</b>
              <span>{visionModels.length ? "Looks at frames to reject menus and lobbies" : "None of your models can see pictures; frame review keeps your current model"}</span>
            </div>
            <select className="input" style={{ width: 280 }} value={vision} onChange={(e) => setVision(e.target.value)} disabled={!visionModels.length}>
              {!visionModels.length && <option value="">No vision model</option>}
              {visionModels.map((m) => (
                <option key={m.id} value={m.id}>
                  {label(m)}
                </option>
              ))}
            </select>
          </div>
          <div className="row" style={{ marginTop: 4, gap: 8 }}>
            <span className="grow small">
              {testing && "Asking the model… the first answer can take a while as it loads."}
              {test?.ok && (
                <span className={test.json ? "" : "faint"}>
                  <span className="chip ok">Answered in {test.seconds} s</span> {test.note}
                </span>
              )}
              {test && !test.ok && <span className="chip bad" title={test.error}>Didn&apos;t answer: {test.error?.slice(0, 120)}</span>}
            </span>
            <button className="btn small" disabled={!text || testing} onClick={runTest}>
              Test
            </button>
            <button className="btn primary small" disabled={!text || busy} onClick={use}>
              {busy ? "Saving…" : "Use these models"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function SafeZonePanel({ settings, onSaved, onToast }: { settings: SettingsView; onSaved: () => void; onToast: (m: string, bad?: boolean) => void }) {
  const [busy, setBusy] = useState(false);
  const value = (settings.captions.safe_zone ?? "all") as SafeZoneId;

  async function pick(id: SafeZoneId) {
    if (id === value) return;
    setBusy(true);
    try {
      await api.saveCaptions({ safe_zone: id });
      onToast(id === "none" ? "Safe zone off" : `Captions keep clear of ${SAFE_ZONE_OPTIONS.find((o) => o.id === id)?.name}`);
      onSaved();
    } catch (e) {
      onToast(e instanceof Error ? e.message : String(e), true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="panel" id="captions">
      <div className="panel-head">
        <span className="icon-tile">
          <Icon.Captions />
        </span>
        <div className="grow">
          <h3>Captions on shorts</h3>
          <p>
            TikTok, YouTube Shorts and Instagram Reels cover the bottom and right of a Short with their buttons, name and
            description. Captions and the hook move clear of the app you pick. Used for new clips; re-render older ones to apply it.
          </p>
        </div>
      </div>
      <span className="pref-label">Keep clear of</span>
      <SafeZonePicker value={value} onChange={pick} zones={settings.safe_zones} disabled={busy} />
    </div>
  );
}

const ALERT_HELP: Record<AlertChannel["id"], { blurb: string; labels: Record<string, string>; placeholders: Record<string, string>; how: string }> = {
  discord: {
    blurb: "A message in your Discord server when clips are ready.",
    labels: { BUCKCLIPS_DISCORD_WEBHOOK_URL: "Webhook URL" },
    placeholders: { BUCKCLIPS_DISCORD_WEBHOOK_URL: "https://discord.com/api/webhooks/…" },
    how: "In Discord: Server Settings → Integrations → Webhooks → New Webhook → Copy Webhook URL.",
  },
  telegram: {
    blurb: "A message from your own Telegram bot.",
    labels: { BUCKCLIPS_TELEGRAM_BOT_TOKEN: "Bot token", BUCKCLIPS_TELEGRAM_CHAT_ID: "Chat ID" },
    placeholders: { BUCKCLIPS_TELEGRAM_BOT_TOKEN: "123456789:AA…", BUCKCLIPS_TELEGRAM_CHAT_ID: "123456789" },
    how: "Make a bot with @BotFather, send it any message, then open api.telegram.org/bot<token>/getUpdates to see your chat ID.",
  },
  webhook: {
    blurb: "A JSON POST to any URL: n8n, Zapier, Make or your own script.",
    labels: { BUCKCLIPS_WEBHOOK_URL: "URL", BUCKCLIPS_WEBHOOK_SECRET: "Signing secret (optional)" },
    placeholders: { BUCKCLIPS_WEBHOOK_URL: "https://…", BUCKCLIPS_WEBHOOK_SECRET: "Any long random text" },
    how: "Each POST has X-Buckclips-Event, and X-Buckclips-Signature (HMAC-SHA256 of the body) when a secret is set. Payload: docs/alerts.md.",
  },
};

function AlertsPanel({ onToast }: { onToast: (m: string, bad?: boolean) => void }) {
  const view = useLoad(() => api.alerts(), []);
  const data = view.data;
  return (
    <div className="panel" id="alerts">
      <div className="panel-head">
        <span className="icon-tile">
          <Icon.Bell />
        </span>
        <div className="grow">
          <h3>Alerts</h3>
          <p>
            Get told when a video&apos;s clips are ready, a run fails or a live session ends: great with Autopilot. Saved in
            your system keychain, like API keys.
          </p>
        </div>
      </div>
      {view.error && <div className="notice bad">{view.error}</div>}
      {data && !data.keychain && (
        <div className="notice warn" style={{ marginBottom: 12 }}>
          No system keychain here: set the variables in <code>.env</code> instead (see docs/alerts.md).
        </div>
      )}
      {data?.channels.map((c) => (
        <AlertRow key={c.id} c={c} enabled={data.keychain} onSaved={(v) => view.setData(v)} onToast={onToast} />
      ))}
    </div>
  );
}

type AgentTab = "code" | "json" | "http";

/** Shell-quote one argument (paths with spaces). */
function sh(arg: string): string {
  return /^[\w@%+=:,./-]+$/.test(arg) ? arg : `'${arg.replace(/'/g, `'\\''`)}'`;
}

function AgentsPanel() {
  const view = useLoad(() => api.agents(), []);
  const [tab, setTab] = useState<AgentTab>("code");
  const [copy, copied] = useCopy();
  const [test, setTest] = useState<{ tab: AgentTab; result: AgentTest } | null>(null);
  const [testing, setTesting] = useState<AgentTab | null>(null);
  const a = view.data;
  async function runTest(t: AgentTab) {
    setTesting(t);
    setTest(null);
    try {
      setTest({ tab: t, result: await api.testAgent(t === "http" ? "http" : "stdio") });
    } catch (e) {
      setTest({ tab: t, result: { ok: false, seconds: 0, tools: [], error: e instanceof Error ? e.message : String(e) } });
    } finally {
      setTesting(null);
    }
  }
  if (view.error) return null; // hosted edition: set up in the account instead
  const envFlags = a ? Object.entries(a.stdio.env).map(([k, v]) => `-e ${sh(`${k}=${v}`)}`).join(" ") : "";
  const snippets: Record<AgentTab, { label: string; hint: string; text: string }> = {
    code: {
      label: "Claude Code",
      hint: "Run this once in a terminal. Then ask Claude Code to make clips.",
      text: a ? `claude mcp add buckclips ${envFlags} -- ${[a.stdio.command, ...a.stdio.args].map(sh).join(" ")}` : "",
    },
    json: {
      label: "Claude Desktop · Cursor",
      hint: "Add to claude_desktop_config.json (Claude Desktop → Settings → Developer → Edit Config) or .cursor/mcp.json, then restart the app.",
      text: a
        ? JSON.stringify({ mcpServers: { buckclips: { command: a.stdio.command, args: a.stdio.args, env: a.stdio.env } } }, null, 2)
        : "",
    },
    http: {
      label: "HTTP",
      hint: a?.http.enabled
        ? "This app is serving MCP over HTTP. Any client that speaks Streamable HTTP can connect."
        : "Start the app with `buckclips serve --mcp` to serve MCP over HTTP too. The command and config above work without it.",
      text: a ? `claude mcp add --transport http buckclips ${a.http.url}` : "",
    },
  };
  const current = snippets[tab];
  const prompt = "Make clips from https://www.twitch.tv/videos/… and copy the best two shorts to ~/Desktop/clips";
  return (
    <div className="panel" id="agents">
      <div className="panel-head">
        <span className="icon-tile">
          <Icon.Spark />
        </span>
        <div className="grow">
          <h3>AI agents (MCP)</h3>
          <p>
            Let Claude, Cursor or another AI agent make, edit and export clips here. They use this computer&apos;s
            buckclips: same projects, same settings, nothing leaves your machine unless your AI provider needs it.
          </p>
        </div>
      </div>
      <div className="seg" role="tablist" style={{ marginBottom: 10 }}>
        {(Object.keys(snippets) as AgentTab[]).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {snippets[t].label}
          </button>
        ))}
      </div>
      <p className="muted" style={{ margin: "0 0 8px" }}>{current.hint}</p>
      <div style={{ position: "relative" }}>
        <pre className="code-block" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all", margin: 0 }}>{current.text || "…"}</pre>
        <button
          className={`btn small ${copied === tab ? "done" : ""}`}
          style={{ position: "absolute", top: 8, right: 8 }}
          disabled={!current.text}
          onClick={() => copy(current.text, tab)}
        >
          {copied === tab ? "Copied" : "Copy"}
        </button>
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 8 }}>
        <span className="grow muted">
          {testing === tab && "Starting buckclips the way your agent would…"}
          {testing !== tab && test?.tab === tab && test.result.ok && (
            <span title={test.result.tools.join(", ")}>
              <span className="chip ok">Connected in {test.result.seconds < 0.1 ? "under 0.1" : test.result.seconds} s</span> {test.result.tools.length} tools ready
            </span>
          )}
          {testing !== tab && test?.tab === tab && !test.result.ok && (
            <span className="chip bad" title={test.result.error ?? ""}>
              Didn&apos;t connect: {test.result.error?.slice(0, 140)}
            </span>
          )}
        </span>
        <button
          className="btn small"
          disabled={!a || !!testing || (tab === "http" && !a.http.enabled)}
          title={tab === "http" && a && !a.http.enabled ? "Start the app with buckclips serve --mcp first" : "Connect like your agent would and list the tools"}
          onClick={() => runTest(tab)}
        >
          {testing === tab ? "Testing…" : "Test"}
        </button>
      </div>
      <p className="muted" style={{ margin: "12px 0 4px" }}>Then try:</p>
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <code className="grow" style={{ whiteSpace: "normal" }}>{prompt}</code>
        <button className={`btn small ${copied === "prompt" ? "done" : ""}`} onClick={() => copy(prompt, "prompt")}>
          {copied === "prompt" ? "Copied" : "Copy"}
        </button>
      </div>
    </div>
  );
}

function AlertRow({ c, enabled, onSaved, onToast }: { c: AlertChannel; enabled: boolean; onSaved: (v: AlertsView) => void; onToast: (m: string, bad?: boolean) => void }) {
  const help = ALERT_HELP[c.id];
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<"save" | "test" | "remove" | null>(null);
  const fromEnv = c.fields.some((f) => f.source === "environment");
  const dirty = Object.values(values).some((v) => v.trim());

  async function run(kind: "save" | "test" | "save-test" | "remove") {
    setBusy(kind === "save-test" ? "test" : kind);
    try {
      if (kind === "save" || kind === "save-test") {
        const sent = Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim()));
        onSaved(await api.saveAlert(c.id, sent));
        setValues({});
        if (kind === "save") {
          onToast(`${c.name} alerts saved`);
          return;
        }
      }
      if (kind === "remove") {
        onSaved(await api.deleteAlert(c.id));
        onToast(`${c.name} alerts removed`);
      } else {
        const r = await api.testAlert(c.id);
        onToast(
          r.ok ? `${kind === "save-test" ? "Saved, and test" : "Test"} sent to ${c.name}: check it arrived` : `${c.name}: ${r.error}`,
          !r.ok,
        );
      }
    } catch (e) {
      onToast(e instanceof Error ? e.message : String(e), true);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="key-row">
      <div className="head">
        <b>{c.name}</b>
        {c.set ? <span className="chip ok">{fromEnv ? "from environment" : "on"}</span> : <span className="chip">off</span>}
        <span className="grow" />
      </div>
      <div className="small faint" style={{ marginBottom: 8 }}>
        {help.blurb}
      </div>
      <div className="stack" style={{ gap: 8 }}>
        {c.fields.map((f) => (
          <div key={f.env} className="row nowrap" style={{ gap: 8 }}>
            <span className="small" style={{ width: 170, flex: "none" }}>
              {help.labels[f.env] ?? f.env}
            </span>
            <input
              className="input mono grow"
              type={f.env.endsWith("_CHAT_ID") ? "text" : "password"}
              autoComplete="off"
              disabled={!enabled}
              placeholder={f.set ? (f.value ?? (f.hint ? `•••• ${f.hint}  (paste to replace)` : "saved (paste to replace)")) : help.placeholders[f.env]}
              value={values[f.env] ?? ""}
              onChange={(e) => setValues((v) => ({ ...v, [f.env]: e.target.value }))}
              aria-label={`${c.name} ${help.labels[f.env] ?? f.env}`}
            />
          </div>
        ))}
      </div>
      <div className="row" style={{ marginTop: 8, gap: 8 }}>
        <span className="grow hint">{help.how}</span>
        {c.set && (
          <button className="btn small ghost" disabled={!!busy || fromEnv} onClick={() => run("remove")}>
            Remove
          </button>
        )}
        {/* Before a channel is saved, the test saves it first (the button was disabled with no hint why). */}
        <button
          className="btn small"
          disabled={(!c.set && !(enabled && dirty)) || !!busy}
          title={!c.set && !dirty ? "Fill in the fields first" : undefined}
          onClick={() => run(c.set && !dirty ? "test" : "save-test")}
        >
          {busy === "test" ? "Sending…" : c.set && !dirty ? "Send test" : "Save & send test"}
        </button>
        <button className="btn primary small" disabled={!enabled || !dirty || !!busy} onClick={() => run("save")}>
          {busy === "save" ? "Saving…" : "Save"}
        </button>
      </div>
    </div>
  );
}

function OutputPanel({ s }: { s: SettingsView }) {
  const [filename, setFilename] = useState("title");
  const [storageError, setStorageError] = useState(false);
  useEffect(() => {
    try { setFilename(localStorage.getItem("buckclips:filename") ?? "title"); }
    catch { setStorageError(true); }
  }, []);
  const rows: [string, React.ReactNode][] = [
    ["Resolution", `up to ${s.render.max_height}p, ${s.render.quality} quality`],
    ["Shorts layout", s.render.short_layout === "auto" ? "facecam on top when there is one, else follow the speaker (people on camera) or the action" : s.render.short_layout],
    ["Captions", s.captions.enabled ? `${s.captions.style} style, ${s.captions.script} script` : "off"],
    ["Transcription", `${s.transcribe.backend}, language ${s.transcribe.language}`],
    ["Live", `“Clip that!” saves the last ${s.live.manual_clip_s} s · OBS port ${s.live.rtmp_port}`],
    ["Projects folder", <code key="p" style={{ wordBreak: "break-all" }}>{s.workspace_root}</code>],
  ];
  return (
    <div className="panel" id="output">
      <div className="panel-head">
        <span className="icon-tile">
          <Icon.Output />
        </span>
        <div className="grow">
          <h3>Output</h3>
          <p>
            Set in <code>buckclips.toml</code>; run <code>buckclips config show</code> to see every option.
          </p>
        </div>
      </div>
      <label className="row">
        Video download names in this browser
        <select className="input" style={{width:"auto"}} value={filename} onChange={e => {
          try {
            localStorage.setItem("buckclips:filename", e.target.value);
            setFilename(e.target.value);
          } catch { setStorageError(true); }
        }}>
          <option value="title">Title</option><option value="format">Format and title</option><option value="id">Clip ID</option>
        </select>
        {storageError && <span role="alert">Browser storage unavailable</span>}
      </label>
      <div className="checks">
        {rows.map(([k, v]) => (
          <div className="checkrow" key={k} style={{ gridTemplateColumns: "160px 1fr" }}>
            <b>{k}</b>
            <span className="dim">{v}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function SystemPanel({ checks, error, onRefresh }: { checks: Check[] | null; error: string | null; onRefresh: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="panel" id="system">
      <div className="panel-head">
        <span className="icon-tile">
          <Icon.Cpu />
        </span>
        <div className="grow">
          <h3>System check</h3>
          <p>FFmpeg, encoders, transcription and downloads on this computer.</p>
        </div>
        <button
          className="btn small"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              await onRefresh();
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy ? "Checking…" : "Check again"}
        </button>
      </div>
      {!checks && !error && <p className="dim small">Checking…</p>}
      {error && <div className="notice bad">{error}</div>}
      {checks && (
        <div className="checks">
          {checks.map((c) => (
            <div className="checkrow" key={c.name}>
              <b>{c.name}</b>
              <span className={`chip ${c.status === "ok" ? "ok" : c.status === "warn" ? "warn" : "bad"}`}>{c.status}</span>
              <div>
                <div className="dim">{c.detail}</div>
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
  );
}
