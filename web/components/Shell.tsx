"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { api, SettingsView } from "@/lib/api";
import { useJobs } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { useTheme } from "@/lib/theme";
import { Icon } from "@/components/Icons";
import { jobTitle, stageProgress } from "@/components/JobProgress";

type NavItem = {
  href: string;
  label: string;
  icon: (p: { className?: string }) => React.ReactElement;
  match: (p: string) => boolean;
  needs?: "live" | "autopilot";
};

const STUDIO: NavItem[] = [
  { href: "/", label: "Create", icon: Icon.Create, match: (p) => p === "/" },
  { href: "/library/", label: "Library", icon: Icon.Library, match: (p) => p.startsWith("/library") || p.startsWith("/project") },
  { href: "/jobs/", label: "Jobs", icon: Icon.Jobs, match: (p) => p.startsWith("/jobs") },
  { href: "/live/", label: "Live", icon: Icon.Live, match: (p) => p.startsWith("/live"), needs: "live" },
  { href: "/autopilot/", label: "Autopilot", icon: Icon.Autopilot, match: (p) => p.startsWith("/autopilot"), needs: "autopilot" },
];

/** The app frame: a sidebar on wide screens, a top bar on phones. */
export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname() ?? "/";
  const { health, me, signOut, ready } = useSession();
  const [menu, setMenu] = useState(false);
  const [theme, toggleTheme] = useTheme();
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const bare = path.startsWith("/login");
  const signedIn = !health?.features.accounts || !!me;
  const jobs = useJobs(ready && !bare && signedIn);
  const hosted = !!health?.features.accounts;

  // Whether clipping is set up (an AI key for every role), for the footer.
  useEffect(() => {
    if (!ready || bare || hosted || !signedIn) return;
    api.settings().then(setSettings, () => setSettings(null));
  }, [ready, bare, hosted, signedIn, path]);

  if (bare) return <>{children}</>;
  const busy = jobs.filter((j) => j.status === "running" || j.status === "queued");
  const live = busy.some((j) => j.kind === "live" && j.status === "running");
  const studio = STUDIO.filter((n) => !n.needs || health?.features[n.needs] !== false);
  const workspace: NavItem[] = [
    { href: "/settings/", label: "Settings", icon: Icon.Settings, match: (p) => p.startsWith("/settings") },
    ...(me?.is_admin ? [{ href: "/admin/", label: "Admin", icon: Icon.Admin, match: (p: string) => p.startsWith("/admin") }] : []),
  ];
  const usage = me?.usage;
  const pct = usage ? Math.min(100, (usage.minutes_used / Math.max(1, usage.minutes_included)) * 100) : 0;
  const link = (n: NavItem) => (
    <Link key={n.href} href={n.href} className={n.match(path) ? "active" : ""}>
      <span className="ico">
        <n.icon />
      </span>
      {n.label}
      {n.href === "/live/" && live && <span className="dot pulse live-dot" />}
      {n.href === "/jobs/" && busy.length > 0 && <span className="count">{busy.length}</span>}
    </Link>
  );
  const running = busy.filter((j) => j.kind !== "live").slice(0, 2);

  return (
    <div className="shell">
      <aside className="sidebar">
        <Link href="/" className="brand">
          <span className="brand-mark">✂</span>
          <span>
            buck<b>clips</b>
          </span>
          {hosted && <span className="brand-tag">cloud</span>}
        </Link>
        <Link href="/" className="new-btn">
          <Icon.Plus />
          New clips
        </Link>
        <nav className="side-nav">{studio.map(link)}</nav>
        <div className="nav-group">Workspace</div>
        <nav className="side-nav">{workspace.map(link)}</nav>
        {running.length > 0 && (
          <Link href="/jobs/" className="side-jobs">
            {running.map((j) => {
              const prog = stageProgress(j);
              return (
                <div key={j.id} className="stack" style={{ gap: 5 }}>
                  <div className="row nowrap">
                    <span className="dot pulse" style={{ color: "var(--ok)" }} />
                    <span className="grow ellipsis" style={{ color: "var(--ink)" }}>
                      {jobTitle(j)}
                    </span>
                  </div>
                  <div className={`bar ${prog.pct == null ? "indet" : ""}`}>
                    <i style={{ width: `${Math.max(4, prog.pct ?? 35)}%` }} />
                  </div>
                  <span className="tiny faint">
                    {prog.label}
                    {prog.pct != null && ` · ${Math.round(prog.pct)}%`}
                  </span>
                </div>
              );
            })}
          </Link>
        )}
        <div className="side-foot">
          <button className="theme-btn" onClick={toggleTheme} aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}>
            {theme === "dark" ? <Icon.Sun /> : <Icon.Moon />}
            {theme === "dark" ? "Light mode" : "Dark mode"}
          </button>
          {usage && (
            <div className="usage">
              <div className="row small" style={{ justifyContent: "space-between" }}>
                <span className="dim">Minutes this month</span>
                <b className="tabular">
                  {Math.round(usage.minutes_used)} / {usage.minutes_included >= 1e8 ? "∞" : usage.minutes_included}
                </b>
              </div>
              <div className="bar">
                <i style={{ width: `${pct}%`, background: pct > 90 ? "var(--bad)" : undefined }} />
              </div>
              <span className="chip" style={{ textTransform: "capitalize" }}>
                {me?.plan} plan
              </span>
            </div>
          )}
          {me && (
            <div className="account">
              <button className="account-btn" onClick={() => setMenu((m) => !m)}>
                <span className="avatar">{(me.name || me.email)[0]?.toUpperCase()}</span>
                <span className="grow ellipsis">{me.name || me.email}</span>
                <span className="faint">▾</span>
              </button>
              {menu && (
                <div className="menu">
                  <div className="small faint ellipsis" style={{ padding: "6px 10px" }}>
                    {me.email}
                  </div>
                  <button onClick={signOut}>Sign out</button>
                </div>
              )}
            </div>
          )}
          {!hosted && (
            <Link href="/settings/" className="side-status">
              <span
                className="dot"
                style={{ color: settings == null ? "var(--ink-faint)" : settings.llm_ready ? "var(--ok)" : "var(--warn)" }}
              />
              {settings == null ? "Running locally" : settings.llm_ready ? "Ready to clip" : "Add an AI key"}
              {health?.version && <span className="ver">v{health.version.replace(/\.dev\d+$/, "")}</span>}
            </Link>
          )}
        </div>
      </aside>
      <div className="content">
        <main className="main">{children}</main>
        <footer className="footer">Only clip content you own or have permission to use.</footer>
      </div>
    </div>
  );
}
