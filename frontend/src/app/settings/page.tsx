"use client";

import { useEffect, useState } from "react";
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
  const [ruleDraft, setRuleDraft] = useState<string | null>(null);
  const [syncMsg, setSyncMsg] = useState("");

  const projectQuery = useQuery({
    queryKey: ["project-detail", activeProjectId],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}`),
    enabled: !!activeProjectId,
  });

  const policy = projectQuery.data?.settings?.approval_policy || {};
  const projectSettings = projectQuery.data?.settings || {};
  const ruleText = ruleDraft ?? projectSettings.project_rule ?? "";
  const ruleDirty = ruleDraft !== null && ruleDraft !== (projectSettings.project_rule ?? "");

  useEffect(() => {
    setRuleDraft(null);
    setSyncMsg("");
  }, [activeProjectId]);

  async function saveRule() {
    await saveProjectSetting({ project_rule: ruleText });
    setRuleDraft(null);
    setSaved("Project rule saved. Every agent now receives it in its context.");
  }

  async function syncRule() {
    if (!activeProjectId) return;
    setSyncMsg("Syncing...");
    try {
      const res = await apiFetch<Record<string, any>>(`/projects/${activeProjectId}/project-rule/sync`, { method: "POST" });
      if (!res.synced) setSyncMsg(`Not synced: ${res.reason}`);
      else if (!res.changed) setSyncMsg(`AGENTS.md on ${res.branch} already matches the project rule.`);
      else
        setSyncMsg(
          `Committed AGENTS.md to ${res.branch} (${String(res.commit_sha).slice(0, 8)})` +
            (res.pushed ? " and pushed." : res.push_error ? `; push failed: ${res.push_error}` : ".")
        );
      qc.invalidateQueries({ queryKey: ["project-detail", activeProjectId] });
    } catch (err) {
      setSyncMsg(err instanceof Error ? err.message : "Sync failed");
    }
  }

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
            <div>
              <h2 className="text-sm font-semibold">Conflict Detection & AI Budget</h2>
              <p className="text-xs text-[var(--text-muted)]">
                Sensitivity trades recall (catch every possible conflict) against precision (only flag what is surely a conflict).
              </p>
            </div>
            <div className="grid md:grid-cols-3 gap-4 text-sm">
              <div>
                <label htmlFor="sensitivity" className="block text-xs font-medium mb-1">Conflict sensitivity</label>
                <select
                  id="sensitivity"
                  className="cc-input"
                  value={projectSettings.conflict_sensitivity || "balanced"}
                  onChange={(e) => saveProjectSetting({ conflict_sensitivity: e.target.value })}
                >
                  <option value="strict">Strict: recall first (any shared file is flagged)</option>
                  <option value="balanced">Balanced (default)</option>
                  <option value="quiet">Quiet: precision first (only shared symbols, APIs or tables)</option>
                </select>
              </div>
              <div>
                <label htmlFor="budget" className="block text-xs font-medium mb-1">AI budget per intent (NTD)</label>
                <input
                  id="budget"
                  key={`budget-${projectSettings.ai_budget_per_intent_ntd}`}
                  type="number"
                  min={0}
                  step={10}
                  className="cc-input w-36"
                  defaultValue={projectSettings.ai_budget_per_intent_ntd ?? 100}
                  onBlur={(e) => saveProjectSetting({ ai_budget_per_intent_ntd: Number(e.target.value) })}
                />
                <p className="text-[11px] text-[var(--text-muted)] mt-1">
                  When reached, agents stop calling the model for this intent and ask for human judgement.
                </p>
              </div>
              <div>
                <label htmlFor="fx" className="block text-xs font-medium mb-1">USD to NTD rate</label>
                <input
                  id="fx"
                  key={`fx-${projectSettings.usd_to_ntd_rate}`}
                  type="number"
                  min={1}
                  step={0.1}
                  className="cc-input w-36"
                  defaultValue={projectSettings.usd_to_ntd_rate ?? 32}
                  onBlur={(e) => saveProjectSetting({ usd_to_ntd_rate: Number(e.target.value) })}
                />
                <p className="text-[11px] text-[var(--text-muted)] mt-1">AI usage is priced in USD; this converts it for the budget.</p>
              </div>
            </div>
          </div>

          <div className="cc-card p-5 space-y-3">
            <div>
              <h2 className="text-sm font-semibold">Project Rule</h2>
              <p className="text-xs text-[var(--text-muted)]">
                Standing rules for this project, like CLAUDE.md. Every CrowdCode agent receives them; the draft check warns when a
                prompt contradicts them; syncing writes them to <code>AGENTS.md</code> in the repository so opencode reads them too.
              </p>
            </div>
            <textarea
              className="cc-textarea font-mono text-xs"
              rows={8}
              placeholder={"- All API endpoints must require authentication.\n- Never store personal data in logs."}
              value={ruleText}
              onChange={(e) => setRuleDraft(e.target.value)}
            />
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={!ruleDirty}
                onClick={saveRule}
                className="px-3 py-1.5 rounded-md bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold disabled:opacity-50"
              >
                Save rule
              </button>
              <button
                type="button"
                disabled={ruleDirty || !(projectSettings.project_rule || "").trim()}
                onClick={syncRule}
                className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-xs font-semibold disabled:opacity-50"
              >
                Sync to AGENTS.md
              </button>
              {projectSettings.project_rule_synced_sha && (
                <span className="text-[11px] text-[var(--text-muted)]">
                  Last synced commit <code>{String(projectSettings.project_rule_synced_sha).slice(0, 8)}</code>
                </span>
              )}
              {syncMsg && <span className="text-xs">{syncMsg}</span>}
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
