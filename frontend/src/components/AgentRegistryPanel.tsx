"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { apiFetch } from "@/lib/api";

type Runtime = { agent: string; requested: string; provider: string; model: string; skip_reason: string };
type Agent = {
  id: string;
  name: string;
  description: string;
  stage: string;
  mode: string;
  model: string;
  steps: number;
  status: string;
  disabled: boolean;
  tools: string[];
  permissions: Array<{ action: string; resource: string; effect: string }>;
  sources: string[];
  system_preview: string;
  runtime: Runtime | null;
};
type Registry = {
  agents: Agent[];
  external_agents: Array<{ id: string; description?: string; mode?: string; model?: string; sources: string[] }>;
  opencode: {
    sources: Array<{ tier: string; path: string; loaded: boolean; error: string; keys: string[] }>;
    agent_files: Array<{ tier: string; path: string; agent_id: string }>;
    default_model: string;
    providers: Array<{ id: string; name: string; package: string; base_url: string; env: string[]; models: string[] }>;
    policies: Array<{ tier: string; action: string; resource: string; effect: string }>;
    instructions: string[];
  };
};

const TIER_LABEL: Record<string, string> = {
  managed: "IT (MDM)",
  system: "IT (system)",
  project: "Project repo",
  global: "User",
  crowdcode: "CrowdCode",
};

export function AgentRegistryPanel({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState<string | null>(null);
  const [modelDraft, setModelDraft] = useState("");
  const q = useQuery({
    queryKey: ["agent-registry", projectId],
    queryFn: () => apiFetch<Registry>(`/projects/${projectId}/agents`),
  });

  async function save(agentId: string, body: Record<string, unknown>) {
    const data = await apiFetch<Registry>(`/projects/${projectId}/agents/${agentId}`, {
      method: "PUT",
      body: JSON.stringify(body),
    });
    qc.setQueryData(["agent-registry", projectId], data);
    setEditing(null);
  }

  if (q.isLoading) return <div className="cc-card p-5 text-xs">Loading agent registry...</div>;
  if (q.error) return <div className="cc-card p-5 text-xs text-red-500">{String(q.error)}</div>;
  const reg = q.data!;

  return (
    <>
      <div className="cc-card p-5 space-y-3">
        <div>
          <h2 className="text-sm font-semibold">Agent Registry</h2>
          <p className="text-xs text-[var(--text-muted)]">
            Every CrowdCode agent is a spec: built-in defaults, then opencode <code>agents</code> blocks and{" "}
            <code>.opencode/agents/*.md</code> files (user, project, IT), then this project&apos;s overrides. The model each agent
            would use is checked against IT policies before any call.
          </p>
        </div>
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead>
              <tr>
                <th scope="col">Agent</th>
                <th scope="col">Stage</th>
                <th scope="col">Model</th>
                <th scope="col">Runs on</th>
                <th scope="col">Defined by</th>
                <th scope="col"></th>
              </tr>
            </thead>
            <tbody>
              {reg.agents.map((a) => (
                <tr key={a.id} className={a.status === "planned" ? "opacity-60" : ""}>
                  <td className="max-w-xs">
                    <div className="font-medium text-sm">
                      {a.name} <code className="text-[11px] text-[var(--text-muted)]">{a.id}</code>
                    </div>
                    <div className="text-xs text-[var(--text-muted)]">{a.description}</div>
                    {a.status === "planned" && <div className="text-[11px] text-amber-600">Planned (Phase 2 funnel layer 2)</div>}
                  </td>
                  <td className="text-xs whitespace-nowrap">
                    {a.stage} · {a.mode}
                    {a.steps > 1 && <> · {a.steps} steps</>}
                  </td>
                  <td className="text-xs">
                    {editing === a.id ? (
                      <input
                        className="cc-input w-44"
                        placeholder="provider/model or blank"
                        value={modelDraft}
                        onChange={(e) => setModelDraft(e.target.value)}
                      />
                    ) : (
                      <code>{a.model || "project default"}</code>
                    )}
                  </td>
                  <td className="text-xs max-w-xs">
                    {a.disabled ? (
                      <span className="text-red-500">disabled</span>
                    ) : a.runtime ? (
                      <>
                        <div>
                          {a.runtime.provider}
                          {a.runtime.model && <> · {a.runtime.model}</>}
                        </div>
                        {a.runtime.skip_reason && (
                          <div className="text-[11px] text-amber-600 dark:text-amber-400">Local fallback: {a.runtime.skip_reason}</div>
                        )}
                      </>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="text-[11px] text-[var(--text-muted)] max-w-[14rem] break-all">{a.sources.join(" → ")}</td>
                  <td className="whitespace-nowrap text-xs">
                    {a.status === "active" &&
                      (editing === a.id ? (
                        <div className="flex gap-1">
                          <button
                            type="button"
                            className="px-2 py-1 rounded bg-blue-600 text-white"
                            onClick={() => save(a.id, modelDraft.trim() ? { model: modelDraft.trim() } : { reset: true })}
                          >
                            Save
                          </button>
                          <button type="button" className="px-2 py-1 rounded border" onClick={() => setEditing(null)}>
                            Cancel
                          </button>
                        </div>
                      ) : (
                        <div className="flex gap-1">
                          <button
                            type="button"
                            className="px-2 py-1 rounded border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                            onClick={() => {
                              setEditing(a.id);
                              setModelDraft(a.model);
                            }}
                          >
                            Model
                          </button>
                          <button
                            type="button"
                            className="px-2 py-1 rounded border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                            onClick={() => save(a.id, { disabled: !a.disabled })}
                          >
                            {a.disabled ? "Enable" : "Disable"}
                          </button>
                        </div>
                      ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {reg.external_agents.length > 0 && (
          <div className="text-xs">
            <span className="font-semibold">Other opencode agents found (not used by CrowdCode): </span>
            {reg.external_agents.map((e) => e.id).join(", ")}
          </div>
        )}
      </div>

      <div className="cc-card p-5 space-y-3">
        <div>
          <h2 className="text-sm font-semibold flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-emerald-500" /> opencode Configuration & Policies
          </h2>
          <p className="text-xs text-[var(--text-muted)]">
            Read in opencode order: user, project repository, then IT system config and MDM. IT policies always win; the project
            and user can only tighten them. Credentials stay in the environment and are never shown or stored here. Endpoints and
            keys are only taken from user or IT config, never from the repository.
          </p>
        </div>
        <div className="grid md:grid-cols-2 gap-4 text-xs">
          <div className="space-y-1">
            <div className="font-semibold">Sources</div>
            {reg.opencode.sources.length === 0 && (
              <p className="text-[var(--text-muted)]">
                No opencode config found on this machine or in the repository, so CrowdCode uses its own provider settings.
              </p>
            )}
            {reg.opencode.sources.map((s) => (
              <div key={s.path}>
                <span className="font-medium">{TIER_LABEL[s.tier] || s.tier}</span> <code>{s.path}</code>{" "}
                {s.loaded ? <span className="text-[var(--text-muted)]">({s.keys.join(", ") || "empty"})</span> : <span className="text-red-500">{s.error}</span>}
              </div>
            ))}
            {reg.opencode.agent_files.map((f) => (
              <div key={f.path}>
                <span className="font-medium">{TIER_LABEL[f.tier] || f.tier}</span> agent <code>{f.agent_id}</code> from <code>{f.path}</code>
              </div>
            ))}
            {reg.opencode.instructions.length > 0 && (
              <div>
                Instructions in repo: <code>{reg.opencode.instructions.join(", ")}</code>
              </div>
            )}
            {reg.opencode.default_model && (
              <div>
                Default model: <code>{reg.opencode.default_model}</code>
              </div>
            )}
          </div>
          <div className="space-y-1">
            <div className="font-semibold">Providers</div>
            {reg.opencode.providers.length === 0 && <p className="text-[var(--text-muted)]">None defined.</p>}
            {reg.opencode.providers.map((p) => (
              <div key={p.id}>
                <code>{p.id}</code> {p.base_url && <>→ {p.base_url}</>} {p.env.length > 0 && <>(key from env {p.env.join(", ")})</>}
                {p.models.length > 0 && <span className="text-[var(--text-muted)]"> models: {p.models.join(", ")}</span>}
              </div>
            ))}
            <div className="font-semibold pt-2">Policies (highest first)</div>
            {reg.opencode.policies.length === 0 && <p className="text-[var(--text-muted)]">No policies: everything is allowed.</p>}
            {reg.opencode.policies.map((p, i) => (
              <div key={i}>
                <span className={p.effect === "deny" ? "text-red-500" : "text-emerald-600"}>{p.effect}</span> <code>{p.action}</code>{" "}
                <code>{p.resource}</code> <span className="text-[var(--text-muted)]">· {TIER_LABEL[p.tier] || p.tier}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}
