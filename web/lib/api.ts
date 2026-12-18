import type { SafeZoneId, Zone } from "@/components/SafeZones";
// Client for the local buckclips API (/api/v1). Types mirror the server's JSON.

export const API = (process.env.NEXT_PUBLIC_API_BASE ?? "") + "/api/v1";

export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";
export type JobKind = "run" | "render" | "best_of" | "live" | "clip";

export interface Job {
  id: string;
  kind: JobKind;
  params: Record<string, unknown>;
  status: JobStatus;
  project: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  hint: string | null;
  progress: {
    stage?: string;
    kind?: string;
    fraction?: number | null;
    message?: string;
    live?: LiveSession;
  };
  result: Record<string, unknown>;
  existing?: boolean;
}

export interface ProjectSummary {
  id: string;
  kind: "vod" | "live";
  title: string;
  source: string | null;
  platform: string | null;
  uploader: string | null;
  duration: number | null;
  created_at: string;
  updated_at: number;
  status: string;
  clip_count: number;
  thumbnail: string | null;
}

export interface Why {
  reason: string | null;
  hook: string | null;
  signals: string[];
  peak: number;
  signal_score: number;
  notes: string[];
  /** 0-100 sub-scores; a part is missing when none of its signals was available. */
  breakdown?: Partial<Record<BreakdownPart, number>>;
  /** How well the clip shows the moment asked for (0-100), when one was asked for. */
  match?: { score: number; text: string | null; reason?: string | null } | null;
}

export type BreakdownPart = "energy" | "chat" | "crowd" | "talk" | "ai";

// Keep in step with PARTS in core/buckclips/detect/breakdown.py.
export const BREAKDOWN_PARTS: { id: BreakdownPart; name: string; hint: string }[] = [
  { id: "energy", name: "Energy", hint: "Loudness, screams, sudden sounds, motion and cuts" },
  { id: "chat", name: "Chat", hint: "How fast and how hyped chat was" },
  { id: "crowd", name: "Crowd", hint: "Viewer clips and YouTube's most replayed" },
  { id: "talk", name: "Talk", hint: "What was said" },
  { id: "ai", name: "AI", hint: "The AI model's own score" },
];

export interface Clip {
  id: string;
  format: "short_9x16" | "long_16x9";
  width: number;
  height: number;
  duration: number;
  fps: number;
  video: string;
  thumbnail: string | null;
  /** Changes with every render; pass it to fileUrl so the browser refetches. */
  version?: string;
  title: string;
  caption: string;
  hashtags: string[];
  post_text: string;
  text_source: "llm" | "fallback" | null;
  captions_burned: boolean;
  encoder: string;
  score: number | null;
  categories: string[];
  why: Why | null;
  missing: boolean;
  plan: {
    path: string;
    start: number;
    end: number;
    segments: { start: number; end: number }[];
    layout: string;
    cam_position?: string;
    cam_shape?: string;
    tracking?: string | null;
    /** Where the clipped part starts in the original video (seconds); 0 for all of it. */
    offset?: number;
    caption_style: string | null;
    caption_look?: CaptionLook | null;
    hook: string | null;
  } | null;
}

export interface Stage {
  name: string;
  status: string;
  duration_s: number | null;
  error: string | null;
  warnings: string[];
}

export interface LiveSession {
  source: string;
  mode: "url" | "rtmp";
  title: string;
  channel: string | null;
  platform: string;
  status: string;
  started_at: string;
  ended_at: string | null;
  recorded_s: number;
  chat_messages: number;
  segments: number;
  gaps: { start: number; end: number; reason: string }[];
  disk_bytes: number;
  end_reason: string | null;
}

export interface LiveClipItem {
  live: {
    id: string;
    kind: "draft" | "final" | "manual";
    start: number;
    end: number;
    trigger: string;
    project: string;
    video: string | null;
    title: string | null;
    status: string;
    note: string | null;
  };
  clip: Clip | null;
}

export interface ProjectDetail extends ProjectSummary {
  /** The run has started but has not written the project yet. */
  pending?: boolean;
  stages: Stage[];
  source_info: {
    title: string;
    input: string;
    platform: string;
    uploader: string | null;
    duration: number;
    chapters: number;
    has_chat: boolean;
    download_mode: string;
  } | null;
  facecam: {
    found: boolean;
    source: string;
    box: { x: number; y: number; w: number; h: number } | null;
    confidence: number;
    reason: string;
    debug_image: string | null;
  } | null;
  clips: Clip[];
  notes: string[];
  partial_reason: string | null;
  llm_ranked: boolean | null;
  run_summary: {
    finished_at: string;
    llm: { spent_usd?: number; calls?: number } | null;
  } | null;
  timeline: string | null;
  gallery: string | null;
  live: {
    session: LiveSession;
    clips: LiveClipItem[];
    spent_usd: number;
    windows_done: number;
    best_of: Clip[];
    best_of_status: string | null;
  } | null;
  jobs: Job[];
}

export interface RoleInfo {
  model: string;
  ready: boolean;
  missing: string[];
  /** Runs on this computer (Ollama, LM Studio, …): free, no key. */
  local?: boolean;
}

export interface LocalModel {
  /** The model string to save, e.g. "ollama_chat/qwen3:8b". */
  id: string;
  name: string;
  size_gb: number | null;
  vision: boolean;
}

export interface LocalModels {
  base: string;
  running: boolean;
  problem: string | null;
  models: LocalModel[];
}

export interface LocalTest {
  ok: boolean;
  seconds: number;
  json?: boolean;
  note?: string | null;
  error?: string;
}

export interface AlertField {
  env: string;
  required: boolean;
  set: boolean;
  source: "keychain" | "environment" | null;
  /** Shown back only for non-secret fields (the Telegram chat ID). */
  value: string | null;
  /** Last 4 characters of a saved secret. */
  hint: string | null;
}

export interface AlertChannel {
  id: "discord" | "telegram" | "webhook";
  name: string;
  set: boolean;
  fields: AlertField[];
}

export interface AlertsView {
  channels: AlertChannel[];
  keychain: boolean;
}

export interface ProviderKey {
  id: string;
  name: string;
  env: string;
  url: string;
  set: boolean;
  source: "keychain" | "environment" | null;
  hint: string | null;
  preset: Record<string, string> | null;
}

export interface SettingsView {
  keys: ProviderKey[] | null;
  keychain: boolean;
  workspace_root: string | null;
  presets: string[];
  /** Signal weights per stream type, e.g. `{ fps: { "audio.onset": 0.9, … } }`. */
  preset_weights?: Record<string, Record<string, number>>;
  detect: { preset: string; short_min_s: number; short_max_s: number };
  models: Record<string, RoleInfo>;
  llm_ready: boolean;
  /** Worst-case AI cost of an hour of video with the current models (0 = all local). */
  cost_per_hour_usd?: number;
  local_ai?: { api_base: string; api_base_kind?: "" | "ollama" | "openai" } | null;
  cost: { max_usd_per_run: number; confirm_above_usd: number };
  rank_enabled: boolean;
  render: { max_height: number; quality: string; short_layout: string };
  captions: { style: string; script: string; enabled: boolean; safe_zone?: SafeZoneId; short_position?: number };
  /** Covered edges of a 9:16 frame per app, as fractions (ADR 0033). */
  safe_zones?: Record<string, Zone>;
  transcribe: { backend: string; language: string };
  live: { manual_clip_s: number; rtmp_port: number; clip_while_live: boolean };
  keys_help: string;
}

export interface Check {
  name: string;
  status: "ok" | "warn" | "fail";
  detail: string;
  fix: string | null;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(API + path, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    window.dispatchEvent(new CustomEvent("buckclips:signed-out"));
  }
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
      else if (Array.isArray(body.detail))
        message = body.detail.map((d: { msg?: string }) => d.msg ?? "").join("; ");
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message);
  }
  return (await res.json()) as T;
}

const post = <T>(path: string, body: unknown = {}) =>
  request<T>(path, { method: "POST", body: JSON.stringify(body) });

export const api = {
  health: () => request<Health>("/health"),
  me: () => request<Me>("/auth/me"),
  authConfig: () => request<{ signup_open: boolean; invite_required: boolean }>("/auth/config"),
  login: (email: string, password: string) => post<Me>("/auth/login", { email, password }),
  signup: (email: string, password: string, name?: string, invite?: string) =>
    post<Me>("/auth/signup", { email, password, name, invite }),
  logout: () => post<{ ok: boolean }>("/auth/logout"),
  adminOverview: () => request<AdminOverview>("/admin/overview"),
  adminUsers: () => request<{ users: AdminUser[] }>("/admin/users"),
  adminSetPlan: (userId: string, plan: string) =>
    request<{ id: string; plan: string }>(`/admin/users/${userId}/plan`, { method: "PUT", body: JSON.stringify({ plan }) }),
  deleteProject: (id: string) =>
    request<{ deleted: string }>(`/projects/${encodeURIComponent(id)}`, { method: "DELETE" }),
  transcript: (project: string, start: number, end: number, sub = "") =>
    request<{ words: TranscriptWord[]; language: string | null }>(
      `/projects/${encodeURIComponent(project)}/transcript?start=${Math.max(0, start)}&end=${end}${sub ? `&sub=${encodeURIComponent(sub.replace(/\/$/, ""))}` : ""}`,
    ),
  plan: (project: string, clipId: string, sub = "") =>
    request<Record<string, unknown>>(`/projects/${encodeURIComponent(project)}/plans/${clipId}${subQuery(sub)}`),
  settings: () => request<SettingsView>("/settings"),
  alerts: () => request<AlertsView>("/settings/alerts"),
  agents: () => request<AgentsView>("/agents"),
  testAgent: (transport: "stdio" | "http") =>
    request<AgentTest>("/agents/test", { method: "POST", body: JSON.stringify({ transport }) }),
  saveAlert: (channel: string, values: Record<string, string>) =>
    request<AlertsView>(`/settings/alerts/${channel}`, { method: "PUT", body: JSON.stringify({ values }) }),
  deleteAlert: (channel: string) => request<AlertsView>(`/settings/alerts/${channel}`, { method: "DELETE" }),
  testAlert: (channel: string) => post<{ ok: boolean; error: string | null }>(`/settings/alerts/${channel}/test`),
  saveKey: (provider: string, value: string) =>
    request<{ keys: ProviderKey[] }>(`/settings/keys/${provider}`, { method: "PUT", body: JSON.stringify({ value }) }),
  deleteKey: (provider: string) => request<{ keys: ProviderKey[] }>(`/settings/keys/${provider}`, { method: "DELETE" }),
  saveCaptions: (body: { safe_zone: SafeZoneId }) =>
    request<{ captions: { safe_zone: SafeZoneId } }>("/settings/captions", { method: "PUT", body: JSON.stringify(body) }),
  saveModels: (body: { preset?: string; api_base?: string; api_base_kind?: "ollama" | "openai" } & Partial<Record<"bulk" | "rank" | "vision" | "package", string>>) =>
    request<{ models: Record<string, string> }>("/settings/models", { method: "PUT", body: JSON.stringify(body) }),
  localModels: (kind: "ollama" | "openai", apiBase = "") =>
    request<LocalModels>("/settings/local-models", { method: "POST", body: JSON.stringify({ kind, api_base: apiBase }) }),
  localTest: (model: string, apiBase = "") =>
    request<LocalTest>("/settings/local-test", { method: "POST", body: JSON.stringify({ model, api_base: apiBase }) }),
  doctor: (refresh = false) =>
    request<{ checks: Check[]; ok: boolean }>(`/doctor${refresh ? "?refresh=true" : ""}`),
  projects: () => request<{ projects: ProjectSummary[] }>("/projects"),
  project: (id: string) => request<ProjectDetail>(`/projects/${encodeURIComponent(id)}`),
  jobs: (project?: string) =>
    request<{ jobs: Job[] }>(`/jobs${project ? `?project=${encodeURIComponent(project)}` : ""}`),
  job: (id: string) => request<Job>(`/jobs/${id}`),
  run: (body: RunOptions) => post<Job>("/runs", body),
  live: (body: LiveOptions) => post<Job>("/live", body),
  cancel: (jobId: string) => post<Job>(`/jobs/${jobId}/cancel`),
  watches: () => request<{ watches: Watch[] }>("/autopilot"),
  addWatch: (body: { url: string; options?: WatchOptions; every_min?: number; backfill?: number; live?: boolean }) =>
    post<Watch>("/autopilot", body),
  updateWatch: (id: string, body: { enabled?: boolean; every_min?: number; options?: WatchOptions; live?: boolean }) =>
    request<Watch>(`/autopilot/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteWatch: (id: string) => request<{ deleted: string }>(`/autopilot/${id}`, { method: "DELETE" }),
  checkWatch: (id: string) => post<Watch>(`/autopilot/${id}/check`),
  render: (project: string, body: { force?: boolean; facecam?: string | null } = {}, sub = "") =>
    post<Job>(`/projects/${encodeURIComponent(project)}/render${subQuery(sub)}`, body),
  bestOf: (project: string) => post<Job>(`/projects/${encodeURIComponent(project)}/best-of`),
  clipThat: (project: string, seconds?: number) =>
    post<{ requested: boolean; seconds: number; job: Job | null }>(
      `/projects/${encodeURIComponent(project)}/clip`,
      { seconds },
    ),
  stopLive: (project: string, skipReview = false) =>
    post<Job>(`/projects/${encodeURIComponent(project)}/stop`, { skip_review: skipReview }),
  editPlan: (project: string, clipId: string, edit: PlanEdit, sub = "") =>
    request<Record<string, unknown>>(
      `/projects/${encodeURIComponent(project)}/plans/${clipId}${subQuery(sub)}`,
      { method: "PUT", body: JSON.stringify(edit) },
    ),
  /** The same caption style and look for every clip of a project. */
  captionsForAll: (project: string, body: { caption_style?: string; caption_look?: CaptionLook }, sub = "") =>
    request<{ changed: number }>(`/projects/${encodeURIComponent(project)}/captions${subQuery(sub)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
};

function subQuery(sub: string): string {
  return sub ? `?sub=${encodeURIComponent(sub.replace(/\/$/, ""))}` : "";
}

export interface Health {
  ok: boolean;
  version: string;
  edition: "local" | "hosted";
  features: { live: boolean; local_paths: boolean; upload: boolean; accounts: boolean; autopilot?: boolean; edition?: string };
}

export interface Me {
  id: string;
  email: string;
  name: string | null;
  plan: string;
  is_admin: boolean;
  usage: { minutes_used: number; minutes_included: number; max_source_minutes: number; max_height: number };
}

export interface AdminOverview {
  users: number;
  new_users_7d: number;
  jobs: Record<string, number>;
  month: { minutes: number; llm_usd: number };
  recent_failures: { id: string; kind: string; error: string | null; finished_at: string | null; email: string | null }[];
  plans: string[];
}

export interface AdminUser {
  id: string;
  email: string;
  name: string | null;
  plan: string;
  is_admin: boolean;
  created_at: string;
  last_login_at: string | null;
  minutes_month: number;
  llm_usd_month: number;
  jobs: number;
}

export interface TranscriptWord {
  start: number;
  end: number;
  text: string;
}

export interface RunOptions {
  source: string;
  preset?: string | null;
  clip_length?: "auto" | "short" | "medium" | "long" | null;
  long_cuts?: boolean | null;
  caption_style?: string | null;
  /** Keep shorts' captions clear of these apps' buttons; omitted = the setting. */
  safe_zone?: SafeZoneId | null;
  llm?: boolean;
  max_cost?: number | null;
  language?: string | null;
  max_height?: number | null;
  facecam?: string | null;
  force?: boolean;
  /** A moment to look for first, in plain words; clips that show it rank first. */
  find?: string | null;
  /** Only clip this part of the video: "1:20:00", "80:00" or seconds. */
  from_time?: string | null;
  to_time?: string | null;
}

export interface WatchOptions {
  preset?: string | null;
  clip_length?: RunOptions["clip_length"];
  caption_style?: string | null;
  llm?: boolean;
  max_cost?: number | null;
  language?: string | null;
  long_cuts?: boolean | null;
  find?: string | null;
}

export interface Clipped {
  video_id: string;
  title: string;
  url: string;
  at: string;
  project: string | null;
  job: string | null;
  /** "live" when Autopilot started a live session for this stream. */
  kind?: "video" | "live";
}

/** A channel Autopilot watches (newest clipped video first in `history`). */
export interface Watch {
  id: string;
  url: string;
  name: string | null;
  options: WatchOptions;
  enabled: boolean;
  every_min: number;
  created_at: string;
  primed: boolean;
  backfill: number;
  last_checked_at: string | null;
  last_error: string | null;
  last_hint: string | null;
  next_check_at: string | null;
  history: Clipped[];
  /** Start a live session by itself when the channel goes live. */
  live: boolean;
  live_checked_at: string | null;
  live_error: string | null;
}

export interface LiveOptions {
  url?: string | null;
  obs?: boolean;
  minutes?: number | null;
  chat?: string | null;
  no_chat?: boolean;
  no_clips?: boolean;
  /** Spoken language ("hi"); detection can miss it under game sound. */
  language?: string | null;
  /** The facecam as fractions "x,y,w,h", or "none"; detected when left out. */
  facecam?: string | null;
}

/** Spoken languages offered in the app ("" = detect). */
export const LANGUAGES: [string, string][] = [
  ["", "Detect automatically"],
  ["en", "English"],
  ["hi", "Hindi / Hinglish"],
  ["es", "Spanish"],
  ["pt", "Portuguese"],
  ["de", "German"],
  ["fr", "French"],
  ["ja", "Japanese"],
  ["ko", "Korean"],
];


export interface PlanEdit {
  hook?: string;
  start?: number;
  end?: number;
  title?: string;
  caption?: string;
  hashtags?: string[];
  caption_style?: string;
  caption_look?: CaptionLook;
  layout?: string;
  cam_position?: string;
  cam_shape?: string;
  crop_follow?: "speaker" | "action";
}

/** Your font, colours (RGB hex, no #) and size on top of a caption style. */
export interface CaptionLook {
  font?: string;
  text?: string;
  accent?: string;
  outline?: string;
  size?: number;
  uppercase?: boolean;
}

// Fonts every buckclips install can draw (bundled in core/buckclips/assets/fonts).
export const CAPTION_FONTS = ["Poppins ExtraBold", "Poppins SemiBold"];

/** How an AI agent connects over MCP (GET /agents). */
export interface AgentsView {
  stdio: { command: string; args: string[]; env: Record<string, string> };
  http: { enabled: boolean; url: string };
}

/** POST /agents/test: whether an agent could connect, and the tools it would see. */
export interface AgentTest {
  ok: boolean;
  seconds: number;
  tools: string[];
  error: string | null;
}

export function fileUrl(project: string, path: string, version?: string | number): string {
  const parts = path.split("/").map(encodeURIComponent).join("/");
  const v = version != null && version !== "" ? `?v=${encodeURIComponent(String(version))}` : "";
  return `${API}/projects/${encodeURIComponent(project)}/files/${parts}${v}`;
}

export function fmtTime(seconds: number | null | undefined): string {
  if (seconds == null || !isFinite(seconds)) return "–";
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return `${h ? h + ":" : ""}${mm}:${String(sec).padStart(2, "0")}`;
}

export function fmtAgo(iso: string | number | null): string {
  if (iso == null) return "";
  const t = typeof iso === "number" ? iso * 1000 : Date.parse(iso);
  const d = (Date.now() - t) / 1000;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return `${Math.floor(d / 86400)} d ago`;
}

export const STAGE_LABELS: Record<string, string> = {
  "ingest.probe": "Read source",
  "ingest.analysis": "Download & prepare",
  "ingest.chat": "Chat",
  transcribe: "Transcribe",
  signals: "Signals",
  "detect.candidates": "Find moments",
  "detect.rank": "AI ranking",
  layout: "Facecam",
  plan: "Edit plans",
  "ingest.ranges": "Fetch clip media",
  render: "Render",
  package: "Titles & thumbnails",
};

export const STAGE_ORDER = Object.keys(STAGE_LABELS);

/** Upload a file with progress (fetch can't report upload progress; XHR can). */
export function uploadFile(
  file: File,
  onProgress: (fraction: number) => void,
): { promise: Promise<{ id: string; name: string; bytes: number }>; abort: () => void } {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<{ id: string; name: string; bytes: number }>((resolve, reject) => {
    xhr.open("PUT", `${API}/uploads/${encodeURIComponent(file.name)}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText));
      else {
        let msg = `Upload failed (${xhr.status})`;
        try {
          msg = JSON.parse(xhr.responseText).detail ?? msg;
        } catch {
          /* not JSON */
        }
        reject(new ApiError(xhr.status, msg));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "Upload failed: the connection dropped."));
    xhr.onabort = () => reject(new ApiError(0, "Upload cancelled."));
    xhr.send(file);
  });
  return { promise, abort: () => xhr.abort() };
}

export function scoreOf(clip: Clip): number | null {
  return clip.score == null ? null : Math.round(Math.max(0, Math.min(1, clip.score)) * 100);
}

// Keep in step with STYLES in core/buckclips/render/captions.py (a test checks it).
// Each has a preview in web/public/captions/<id>.webp (scripts/caption_previews.py).
export const CAPTION_STYLES: { id: string; name: string; hint: string }[] = [
  { id: "bold", name: "Bold", hint: "Big white words, yellow active word" },
  { id: "pop", name: "Pop", hint: "The active word grows, high energy" },
  { id: "punch", name: "Punch", hint: "Active word on a green box" },
  { id: "loud", name: "Loud", hint: "Huge yellow words, red active word" },
  { id: "neon", name: "Neon", hint: "Glowing cyan, magenta active word" },
  { id: "highlighter", name: "Highlighter", hint: "Dark box, green marker on the active word" },
  { id: "boxed", name: "Boxed", hint: "Words on a dark box, easy to read" },
  { id: "social", name: "Social", hint: "Sentence case, red active word" },
  { id: "podcast", name: "Podcast", hint: "Calm sentence case, warm highlight" },
  { id: "minimal", name: "Minimal", hint: "Small text on a soft box" },
  { id: "clean", name: "Clean", hint: "Subtle, sentence case, no highlight" },
];

export const PRESET_LABELS: Record<string, string> = {
  default: "Any game",
  fps: "Shooter (FPS)",
  moba: "MOBA / strategy",
  horror: "Horror",
  chatting: "Just chatting / IRL",
};
