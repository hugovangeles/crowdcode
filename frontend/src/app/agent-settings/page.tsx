"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot } from "lucide-react";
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

  const settings = projectQuery.data?.settings;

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
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <Bot className="w-5 h-5 text-blue-500" />
              AI Agent & Central Orchestration Settings
            </h1>
            <p className="text-sm text-[var(--text-muted)]">
              Configure execution mode (Strict Sequential vs. Controlled Parallel Git Worktrees) and inspect real coding-agent adapter availability.
            </p>
          </div>

          {msg && <div className="p-2.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-xs">{msg}</div>}

          {settings && (
            <div className="cc-card p-5 grid md:grid-cols-3 gap-4">
              <div>
                <label className="block text-xs font-semibold mb-1">Execution Mode</label>
                <select
                  className="cc-select"
                  value={settings.execution_mode}
                  onChange={(e) => updateSettings({ execution_mode: e.target.value })}
                >
                  <option value="strict_sequential">Mode A: Strict Sequential (Default)</option>
                  <option value="controlled_parallel">Mode B: Controlled Parallel (Worktrees)</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-semibold mb-1">Reasoning LLM Provider</label>
                <select
                  className="cc-select"
                  value={settings.preferred_llm_provider}
                  onChange={(e) => updateSettings({ preferred_llm_provider: e.target.value })}
                >
                  <option value="auto">Auto (opencode model when set up, else local analyzer)</option>
                  <option value="local_dev">CrowdCode Local Semantic Analyzer</option>
                  <option value="opencode">opencode config (agent model or default `model`)</option>
                  <option value="openai">OpenAI (Requires Key in Integrations)</option>
                  <option value="anthropic">Anthropic Claude (Requires Key)</option>
                  <option value="gemini">Google Gemini (Requires Key)</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-semibold mb-1">Central Coding Agent</label>
                <select
                  className="cc-select"
                  value={settings.preferred_coding_agent}
                  onChange={(e) => updateSettings({ preferred_coding_agent: e.target.value })}
                >
                  {(capsQuery.data || []).map((ag) => (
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
            <h2 className="text-sm font-semibold">Provider Adapter Diagnostics (Real Runtime Checks)</h2>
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
