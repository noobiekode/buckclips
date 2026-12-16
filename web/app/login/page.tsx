"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <Login />
    </Suspense>
  );
}

function Login() {
  const router = useRouter();
  const params = useSearchParams();
  const next = params?.get("next") || "/";
  const { health, me, refresh } = useSession();
  const config = useLoad(() => api.authConfig(), []);
  const [mode, setMode] = useState<"in" | "up">("in");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [invite, setInvite] = useState(params?.get("invite") ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // The local edition has no accounts; signed-in users don't need this page.
  useEffect(() => {
    if (health && !health.features.accounts) router.replace("/");
    else if (me) router.replace(next.startsWith("/") ? next : "/");
  }, [health, me, next, router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (mode === "in") await api.login(email, password);
      else await api.signup(email, password, name || undefined, invite || undefined);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const canSignUp = config.data?.signup_open !== false;
  return (
    <div className="auth-wrap">
      <form className="auth" onSubmit={submit}>
        <div className="brand">
          <span className="brand-mark">✂</span> buckclips
        </div>
        <div className="panel">
          <h1>{mode === "in" ? "Welcome back" : "Create your account"}</h1>
          <p className="small dim" style={{ margin: "-6px 0 4px", textAlign: "center" }}>
            {mode === "in"
              ? "Sign in to find the best moments in your streams."
              : "Turn streams and VODs into ready-to-post clips. Free to start."}
          </p>
          {mode === "up" && (
            <label className="field">
              Name
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
            </label>
          )}
          <label className="field">
            Email
            <input className="input" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" autoFocus />
          </label>
          <label className="field">
            Password
            <input
              className="input"
              type="password"
              required
              minLength={mode === "up" ? 8 : 1}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === "in" ? "current-password" : "new-password"}
            />
          </label>
          {mode === "up" && config.data?.invite_required && (
            <label className="field">
              Invite code
              <input className="input" required value={invite} onChange={(e) => setInvite(e.target.value)} />
            </label>
          )}
          {error && <div className="notice bad small">{error}</div>}
          <button className="btn primary big" disabled={busy}>
            {busy ? "One moment…" : mode === "in" ? "Sign in" : "Create account"}
          </button>
          {canSignUp && (
            <p className="small dim" style={{ margin: 0, textAlign: "center" }}>
              {mode === "in" ? "New here? " : "Already have an account? "}
              <a
                href="#"
                onClick={(e) => {
                  e.preventDefault();
                  setMode(mode === "in" ? "up" : "in");
                  setError(null);
                }}
              >
                {mode === "in" ? "Create an account" : "Sign in"}
              </a>
            </p>
          )}
        </div>
        <p className="tiny faint" style={{ textAlign: "center" }}>
          By continuing you confirm you only clip content you own or have permission to use.
        </p>
      </form>
    </div>
  );
}
