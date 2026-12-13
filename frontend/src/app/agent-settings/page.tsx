"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { StatusBadge } from "@/components/StatusBadge";
import { AgentRegistryPanel } from "@/components/AgentRegistryPanel";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function AgentSettingsPage() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [msg, setMsg] = useState("");

  const projectQuery = useQuery({
    queryKey: ["project-detail", activeProjectId],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}`),
    enabled: !!activeProjectId,
  });

  const capsQuery = useQuery({
    queryKey: ["agent-capabilities"],
    queryFn: () => apiFetch<Array<Record<string, any>>>("/agents/capabilities"),
  });

  const modelsQuery = useQuery({
    queryKey: ["session-models", activeProjectId],
    queryFn: () =>
      apiFetch<{ models: Array<{ ref: string; provider: string; model: string; source: string }>; default_model?: { ref: string; label: string; source: string } }>(
        `/projects/${activeProjectId}/session-models`
      ),
    enabled: !!activeProjectId,
  });

  const settings = projectQuery.data?.settings;
  const models = modelsQuery.data?.models || [];
  const llmConnected = models.length > 0 || !!modelsQuery.data?.default_model?.ref;
  // Old provider-only values ("openai", "local_dev", "opencode") read as Auto: the model list replaces them.
  const reasoningValue = settings && (settings.preferred_llm_provider.includes(":") || settings.preferred_llm_provider.includes("/")) ? settings.preferred_llm_provider : "auto";

  async function updateSettings(patch: Record<string, unknown>) {
    if (!activeProjectId) return;
    setMsg("");
    await apiFetch(`/projects/${activeProjectId}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    setMsg("Agent orchestration settings saved.");
    qc.invalidateQueries({ queryKey: ["project-detail", activeProjectId] });
    qc.invalidateQueries({ queryKey: ["agent-registry", activeProjectId] });
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">

          {msg && <div className="p-2.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-xs">{msg}</div>}

          {settings && (
            <div className="cc-card p-5 grid md:grid-cols-3 gap-4">
              <div>
                <label className="block text-xs font-semibold mb-1">Execution</label>
                <select
                  className="cc-select"
                  value={settings.execution_mode}
                  onChange={(e) => updateSettings({ execution_mode: e.target.value })}
                >
                  <option value="strict_sequential">One at a time</option>
                  <option value="controlled_parallel">Parallel</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-semibold mb-1">Merging</label>
                <select
                  className="cc-select"
                  value={settings.auto_merge === false ? "manual" : "auto"}
                  onChange={(e) => updateSettings({ auto_merge: e.target.value === "auto" })}
                >
                  <option value="auto">Automatic</option>
                  <option value="manual">Manual approval</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-semibold mb-1">Reasoning model</label>
                {llmConnected ? (
                  <select className="cc-select" value={reasoningValue} onChange={(e) => updateSettings({ preferred_llm_provider: e.target.value })}>
                    <option value="auto">
                      Auto{modelsQuery.data?.default_model?.ref ? `: ${modelsQuery.data.default_model.label}` : ""}
                    </option>
                    {models.map((m) => (
                      <option key={m.ref} value={m.ref}>
                        {m.model} ({m.provider})
                      </option>
                    ))}
                    {reasoningValue !== "auto" && !models.some((m) => m.ref === reasoningValue) && <option value={reasoningValue}>{reasoningValue}</option>}
                  </select>
                ) : (
                  <select className="cc-select" value="auto" disabled>
                    <option value="auto">Offline (no model connected)</option>
                  </select>
                )}
              </div>
              <div>
                <label className="block text-xs font-semibold mb-1">Central Coding Agent</label>
                <select
                  className="cc-select"
                  value={settings.preferred_coding_agent}
                  onChange={(e) => updateSettings({ preferred_coding_agent: e.target.value })}
                >
                  {(capsQuery.data || [])
                    .filter((ag) => ag.id !== "agent_session")
                    .map((ag) => (
                      <option key={ag.id} value={ag.id}>
                        {ag.display_name} ({ag.status})
                      </option>
                    ))}
                </select>
              </div>
            </div>
          )}

          {activeProjectId && <AgentRegistryPanel projectId={activeProjectId} />}

          <div className="cc-card p-5 space-y-3">
            <h2 className="text-sm font-semibold">Diagnostics</h2>
            <div className="grid md:grid-cols-2 gap-3">
              {(capsQuery.data || []).map((ag) => (
                <div key={ag.id} className="p-3.5 rounded-lg border border-[var(--border-subtle)] space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-sm">{ag.display_name}</span>
                    <StatusBadge value={ag.status} />
                  </div>
                  <p className="text-xs text-[var(--text-muted)]">{ag.reason}</p>
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Capabilities: {(ag.capabilities || []).join(", ")}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </AppShell>
    </AuthGate>
  );
}
