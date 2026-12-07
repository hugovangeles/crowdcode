"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Settings } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function SettingsPage() {
  const qc = useQueryClient();
  const { activeProjectId, theme, setTheme } = useAppStore();
  const [saved, setSaved] = useState("");

  const projectQuery = useQuery({
    queryKey: ["project-detail", activeProjectId],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}`),
    enabled: !!activeProjectId,
  });

  const policy = projectQuery.data?.settings?.approval_policy || {};

  async function savePolicy(patch: Record<string, unknown>) {
    if (!activeProjectId) return;
    setSaved("");
    await apiFetch(`/projects/${activeProjectId}`, {
      method: "PATCH",
      body: JSON.stringify({ approval_policy: { ...policy, ...patch } }),
    });
    setSaved("Approval governance policy updated.");
    qc.invalidateQueries({ queryKey: ["project-detail", activeProjectId] });
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <Settings className="w-5 h-5 text-blue-500" />
              Project Governance & Appearance Settings
            </h1>
          </div>

          {saved && <div className="p-2.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-xs">{saved}</div>}

          <div className="cc-card p-5 space-y-4">
            <h2 className="text-sm font-semibold">Consensus Approval Policy</h2>
            <div className="grid md:grid-cols-2 gap-4 text-sm">
              <div>
                <label className="block text-xs font-medium mb-1">Minimum Approvals Required</label>
                <input
                  type="number"
                  min={1}
                  max={10}
                  className="cc-input w-36"
                  value={policy.min_approvals ?? 2}
                  onChange={(e) => savePolicy({ min_approvals: Number(e.target.value) })}
                />
              </div>
              <div className="flex items-center gap-2 pt-5">
                <input
                  id="req-stakeholders"
                  type="checkbox"
                  checked={!!policy.require_all_conflict_stakeholders}
                  onChange={(e) =>
                    savePolicy({ require_all_conflict_stakeholders: e.target.checked })
                  }
                />
                <label htmlFor="req-stakeholders" className="text-xs font-medium">
                  Require all conflicting stakeholders to approve resolution
                </label>
              </div>
            </div>
          </div>

          <div className="cc-card p-5 space-y-3">
            <h2 className="text-sm font-semibold">Interface Theme</h2>
            <div className="flex gap-2">
              {(["system", "light", "dark"] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setTheme(t)}
                  className={`px-3 py-1.5 rounded-md text-xs font-semibold border capitalize ${
                    theme === t
                      ? "bg-blue-600 text-white border-blue-600"
                      : "border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>
          </div>
        </div>
      </AppShell>
    </AuthGate>
  );
}
