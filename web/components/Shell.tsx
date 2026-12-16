"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { useJobs } from "@/lib/hooks";
import { useSession } from "@/lib/session";

const NAV = [
  { href: "/", label: "Home", icon: "⌂", match: (p: string) => p === "/" || p.startsWith("/project") },
  { href: "/live/", label: "Live", icon: "◉", match: (p: string) => p.startsWith("/live"), needs: "live" as const },
  { href: "/settings/", label: "Settings", icon: "⚙", match: (p: string) => p.startsWith("/settings") },
];

/** The app frame: a sidebar on wide screens, a top bar on phones. */
export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname() ?? "/";
  const { health, me, signOut, ready } = useSession();
  const [menu, setMenu] = useState(false);
  const bare = path.startsWith("/login");
  const signedIn = !health?.features.accounts || !!me;
  const jobs = useJobs(ready && !bare && signedIn);
  if (bare) return <>{children}</>;
  const busy = jobs.filter((j) => j.status === "running" || j.status === "queued");
  const live = busy.some((j) => j.kind === "live" && j.status === "running");
  const nav = [
    ...NAV.filter((n) => !n.needs || health?.features[n.needs] !== false),
    ...(me?.is_admin ? [{ href: "/admin/", label: "Admin", icon: "★", match: (p: string) => p.startsWith("/admin") }] : []),
  ];
  const usage = me?.usage;
  const pct = usage ? Math.min(100, (usage.minutes_used / Math.max(1, usage.minutes_included)) * 100) : 0;

  return (
    <div className="shell">
      <aside className="sidebar">
        <Link href="/" className="brand">
          <span className="brand-mark">✂</span>
          <span>buckclips</span>
          {health?.features.accounts && <span className="brand-tag">cloud</span>}
        </Link>
        <nav className="side-nav">
          {nav.map((n) => (
            <Link key={n.href} href={n.href} className={n.match(path) ? "active" : ""}>
              <span className="ico">{n.icon}</span>
              {n.label}
              {n.href === "/live/" && live && <span className="dot pulse live-dot" />}
            </Link>
          ))}
        </nav>
        {busy.length > 0 && (
          <div className="side-jobs">
            <span className="dot pulse" style={{ color: "var(--accent)" }} />
            {busy.length} job{busy.length > 1 ? "s" : ""} working
          </div>
        )}
        <div className="side-foot">
          {usage && (
            <div className="usage">
              <div className="row small" style={{ justifyContent: "space-between" }}>
                <span className="dim">Minutes this month</span>
                <b>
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
          {!health?.features.accounts && <div className="small faint">Running on this computer</div>}
        </div>
      </aside>
      <div className="content">
        <main className="main">{children}</main>
        <footer className="footer">Only clip content you own or have permission to use.</footer>
      </div>
    </div>
  );
}
