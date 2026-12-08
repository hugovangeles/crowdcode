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
  const projectSettings = projectQuery.data?.settings || {};

  const prefsQuery = useQuery({
    queryKey: ["notification-prefs"],
    queryFn: () => apiFetch<Record<string, any>>(`/notifications/preferences`),
  });
  const muted: string[] = prefsQuery.data?.muted_event_types || [];

  async function toggleMute(eventType: string, mute: boolean) {
    const next = mute ? [...muted, eventType] : muted.filter((m) => m !== eventType);
    await apiFetch(`/notifications/preferences`, {
      method: "PUT",
      body: JSON.stringify({ muted_event_types: next, muted_project_ids: prefsQuery.data?.muted_project_ids || [] }),
    });
    qc.invalidateQueries({ queryKey: ["notification-prefs"] });
  }

  async function saveProjectSetting(patch: Record<string, unknown>) {
    if (!activeProjectId) return;
    setSaved("");
    await apiFetch(`/projects/${activeProjectId}`, { method: "PATCH", body: JSON.stringify(patch) });
    setSaved("Project execution settings updated.");
    qc.invalidateQueries({ queryKey: ["project-detail", activeProjectId] });
  }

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

          <div className="cc-card p-5 space-y-4">
            <h2 className="text-sm font-semibold">Execution & Merge Gate</h2>
            <div className="grid md:grid-cols-2 gap-4 text-sm">
              <div>
                <label htmlFor="exec-mode" className="block text-xs font-medium mb-1">Execution mode</label>
                <select
                  id="exec-mode"
                  className="cc-input"
                  value={projectSettings.execution_mode || "strict_sequential"}
                  onChange={(e) => saveProjectSetting({ execution_mode: e.target.value })}
                >
                  <option value="strict_sequential">Strict sequential (one task at a time)</option>
                  <option value="controlled_parallel">Controlled parallel (up to 3 worktrees)</option>
                </select>
              </div>
              <div>
                <label htmlFor="queue-sched" className="block text-xs font-medium mb-1">Queue scheduling</label>
                <select
                  id="queue-sched"
                  className="cc-input"
                  value={projectSettings.queue_scheduling || "priority"}
                  onChange={(e) => saveProjectSetting({ queue_scheduling: e.target.value })}
                >
                  <option value="priority">Priority first</option>
                  <option value="fifo">First in, first out</option>
                </select>
              </div>
              <div className="flex items-center gap-2 md:col-span-2">
                <input
                  id="ai-review-gate"
                  type="checkbox"
                  checked={!!projectSettings.require_ai_review_gate}
                  onChange={(e) => saveProjectSetting({ require_ai_review_gate: e.target.checked })}
                />
                <label htmlFor="ai-review-gate" className="text-xs font-medium">
                  Block merges when the AI code review reports errors (otherwise the review is advisory only)
                </label>
              </div>
            </div>
          </div>

          <div className="cc-card p-5 space-y-3">
            <h2 className="text-sm font-semibold">My Notifications</h2>
            <p className="text-xs text-[var(--text-muted)]">{prefsQuery.data?.note}</p>
            <div className="grid md:grid-cols-2 gap-2 text-xs">
              {[
                ["intent.*", "New and updated intents"],
                ["conflict.*", "Conflict broadcasts"],
                ["decision.*", "Decision approvals"],
                ["execution.*", "Execution progress and results"],
                ["pull_request.*", "Pull requests ready for review"],
                ["validation.*", "Validation failures"],
                ["merge.*", "Merge conflicts"],
              ].map(([key, label]) => (
                <label key={key} className="flex items-center gap-2">
                  <input type="checkbox" checked={!muted.includes(key)} onChange={(e) => toggleMute(key, !e.target.checked)} />
                  {label}
                </label>
              ))}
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
