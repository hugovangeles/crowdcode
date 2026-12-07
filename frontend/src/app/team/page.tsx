"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Users } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

const ALL_ROLES = ["project_admin", "product_owner", "developer", "observer"];

export default function TeamPage() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [identifier, setIdentifier] = useState("");
  const [selectedRoles, setSelectedRoles] = useState<string[]>(["developer"]);
  const [msg, setMsg] = useState("");

  const projectQuery = useQuery({
    queryKey: ["project-detail", activeProjectId],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}`),
    enabled: !!activeProjectId,
  });

  function toggleRole(r: string) {
    setSelectedRoles((prev) => (prev.includes(r) ? prev.filter((x) => x !== r) : [...prev, r]));
  }

  async function assignMember(e: React.FormEvent) {
    e.preventDefault();
    if (!activeProjectId || selectedRoles.length === 0) return;
    setMsg("");
    try {
      await apiFetch(`/projects/${activeProjectId}/members`, {
        method: "POST",
        body: JSON.stringify({ email_or_username: identifier, roles: selectedRoles }),
      });
      setIdentifier("");
      setMsg("Project member roles updated.");
      qc.invalidateQueries({ queryKey: ["project-detail", activeProjectId] });
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "Failed to update member");
    }
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <Users className="w-5 h-5 text-blue-500" />
              Team Members & Role-Based Access Control
            </h1>
            <p className="text-sm text-[var(--text-muted)]">
              Users may hold multiple roles (`project_admin`, `product_owner`, `developer`, `observer`).
            </p>
          </div>

          <div className="cc-card p-5 space-y-4">
            <h2 className="text-sm font-semibold">Assign / Update Member Roles</h2>
            <form onSubmit={assignMember} className="space-y-3">
              <div className="grid md:grid-cols-2 gap-3">
                <input
                  className="cc-input"
                  required
                  placeholder="Username or email (e.g., jimmy or bear)"
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                />
                <div className="flex flex-wrap items-center gap-3">
                  {ALL_ROLES.map((r) => (
                    <label key={r} className="inline-flex items-center gap-1.5 text-xs">
                      <input
                        type="checkbox"
                        checked={selectedRoles.includes(r)}
                        onChange={() => toggleRole(r)}
                      />
                      {r}
                    </label>
                  ))}
                </div>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-xs text-[var(--text-muted)]">{msg}</span>
                <button type="submit" className="px-4 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-semibold">
                  Save Role Assignment
                </button>
              </div>
            </form>
          </div>

          <div className="cc-card p-5">
            <div className="cc-table-wrap">
              <table className="cc-table">
                <thead>
                  <tr>
                    <th scope="col">Member</th>
                    <th scope="col">Username</th>
                    <th scope="col">Email</th>
                    <th scope="col">Project Roles</th>
                  </tr>
                </thead>
                <tbody>
                  {(projectQuery.data?.members || []).map((m: Record<string, any>) => (
                    <tr key={m.id}>
                      <td className="font-medium">{m.full_name}</td>
                      <td className="text-xs font-mono">@{m.username}</td>
                      <td className="text-xs text-[var(--text-muted)]">{m.email}</td>
                      <td className="text-xs">{(m.roles || []).join(", ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </AppShell>
    </AuthGate>
  );
}
