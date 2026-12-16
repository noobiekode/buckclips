"use client";

import { useState } from "react";
import { api, fmtAgo } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Toast, useToast } from "@/components/Toast";

/** The hosted edition's admin view: totals, recent failures, users and their plans. */
export default function AdminPage() {
  const { me } = useSession();
  const overview = useLoad(() => api.adminOverview(), []);
  const users = useLoad(() => api.adminUsers(), []);
  const [toast, showToast] = useToast();
  const [filter, setFilter] = useState("");
  if (me && !me.is_admin) return <div className="notice bad">Admins only.</div>;
  const ov = overview.data;
  const list = (users.data?.users ?? []).filter((u) => !filter || u.email.toLowerCase().includes(filter.toLowerCase()));

  return (
    <>
      <h1>Admin</h1>
      {(overview.error || users.error) && <div className="notice bad">{overview.error ?? users.error}</div>}
      {ov && (
        <div className="panel" style={{ marginTop: 16 }}>
          <div className="stats">
            <div className="stat">
              <b>{ov.users}</b>
              <span>users</span>
            </div>
            <div className="stat">
              <b>{ov.new_users_7d}</b>
              <span>new this week</span>
            </div>
            <div className="stat">
              <b>{ov.month.minutes}</b>
              <span>minutes this month</span>
            </div>
            <div className="stat">
              <b>${ov.month.llm_usd.toFixed(2)}</b>
              <span>AI spend this month</span>
            </div>
            <div className="stat">
              <b>{(ov.jobs.running ?? 0) + (ov.jobs.queued ?? 0)}</b>
              <span>jobs running / queued</span>
            </div>
            <div className="stat">
              <b>{ov.jobs.failed ?? 0}</b>
              <span>failed jobs (all time)</span>
            </div>
          </div>
        </div>
      )}
      {ov && ov.recent_failures.length > 0 && (
        <>
          <h2>Recent failures</h2>
          <div className="panel">
            {ov.recent_failures.map((f) => (
              <div key={f.id} className="job">
                <span className="chip bad">{f.kind}</span>
                <span className="small dim" style={{ minWidth: 160 }}>
                  {f.email ?? "?"}
                </span>
                <span className="grow small ellipsis" title={f.error ?? ""}>
                  {f.error}
                </span>
                <span className="small faint">{fmtAgo(f.finished_at)}</span>
              </div>
            ))}
          </div>
        </>
      )}
      <h2>
        Users <span className="chip">{users.data?.users.length ?? 0}</span>
      </h2>
      <input className="input" placeholder="Filter by email" value={filter} onChange={(e) => setFilter(e.target.value)} style={{ maxWidth: 320, marginBottom: 12 }} />
      <div className="panel" style={{ overflowX: "auto" }}>
        <table className="table">
          <thead>
            <tr>
              <th>Email</th>
              <th>Plan</th>
              <th>Minutes (month)</th>
              <th>AI $ (month)</th>
              <th>Jobs</th>
              <th>Joined</th>
              <th>Last sign-in</th>
            </tr>
          </thead>
          <tbody>
            {list.map((u) => (
              <tr key={u.id}>
                <td>
                  {u.email}
                  {u.name && <div className="tiny faint">{u.name}</div>}
                </td>
                <td>
                  <select
                    className="input"
                    value={u.plan}
                    style={{ padding: "4px 8px", width: "auto" }}
                    onChange={async (e) => {
                      try {
                        await api.adminSetPlan(u.id, e.target.value);
                        showToast(`${u.email} → ${e.target.value}`);
                        users.reload();
                      } catch (err) {
                        showToast(err instanceof Error ? err.message : String(err), true);
                      }
                    }}
                  >
                    {(ov?.plans ?? [u.plan]).map((p) => (
                      <option key={p} value={p}>
                        {p}
                      </option>
                    ))}
                  </select>
                </td>
                <td>{u.minutes_month}</td>
                <td>${u.llm_usd_month.toFixed(3)}</td>
                <td>{u.jobs}</td>
                <td className="small dim">{fmtAgo(u.created_at)}</td>
                <td className="small dim">{u.last_login_at ? fmtAgo(u.last_login_at) : "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Toast toast={toast} />
    </>
  );
}
