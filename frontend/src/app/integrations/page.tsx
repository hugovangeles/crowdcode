"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function IntegrationsPage() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState("");
  const [models, setModels] = useState<Record<string, { list: string[]; error: string; loading: boolean }>>({});
  const [tests, setTests] = useState<Record<string, { ok: boolean; message: string } | "running">>({});

  const integrations = useQuery({
    queryKey: ["integrations", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/integrations`),
    enabled: !!activeProjectId,
  });

  async function saveIntegration(item: Record<string, any>) {
    if (!activeProjectId) return;
    setMsg("");
    await apiFetch(`/projects/${activeProjectId}/integrations`, {
      method: "POST",
      body: JSON.stringify({
        provider_type: item.provider_type,
        provider_name: item.provider_name,
        secret_value: secrets[item.provider_name] || "",
        is_enabled: true,
      }),
    });
    setSecrets((p) => ({ ...p, [item.provider_name]: "" }));
    setMsg(`Saved encrypted configuration for ${item.display_name}.`);
    qc.invalidateQueries({ queryKey: ["integrations", activeProjectId] });
  }

  async function loadModels(name: string) {
    if (!activeProjectId || models[name]?.loading) return;
    setModels((p) => ({ ...p, [name]: { list: p[name]?.list || [], error: "", loading: true } }));
    const res = await apiFetch<{ models: string[]; error: string }>(`/projects/${activeProjectId}/integrations/${name}/models`).catch(
      (e: Error) => ({ models: [] as string[], error: e.message }),
    );
    setModels((p) => ({ ...p, [name]: { list: res.models, error: res.error, loading: false } }));
  }

  async function saveModel(item: Record<string, any>, model: string) {
    if (!activeProjectId || !model) return;
    await apiFetch(`/projects/${activeProjectId}/integrations`, {
      method: "POST",
      body: JSON.stringify({ provider_type: item.provider_type, provider_name: item.provider_name, config_public: { model }, is_enabled: true }),
    });
    setTests((p) => ({ ...p, [item.provider_name]: undefined as any }));
    setMsg(`${item.display_name} now uses ${model}.`);
    qc.invalidateQueries({ queryKey: ["integrations", activeProjectId] });
    qc.invalidateQueries({ queryKey: ["session-models", activeProjectId] });
  }

  async function testKey(name: string) {
    if (!activeProjectId) return;
    setTests((p) => ({ ...p, [name]: "running" }));
    const res = await apiFetch<{ ok: boolean; message: string }>(`/projects/${activeProjectId}/integrations/${name}/test`, { method: "POST" }).catch(
      (e: Error) => ({ ok: false, message: e.message }),
    );
    setTests((p) => ({ ...p, [name]: res }));
  }

  return (
    <AuthGate>
      <AppShell description="Connect the AI model providers CrowdCode uses. Keys are encrypted at rest and never exposed in logs or the browser.">
        <div className="space-y-6">

          {msg && <div className="p-2.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-xs">{msg}</div>}

          <div className="grid md:grid-cols-2 gap-4">
            {(integrations.data || []).map((item) => (
              <div key={`${item.provider_type}-${item.provider_name}`} className="cc-card p-4 space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="font-semibold text-sm">{item.display_name}</div>
                    <div className="text-xs text-[var(--text-muted)]">{item.note}</div>
                  </div>
                  <StatusBadge value={item.status} />
                </div>

                {item.provider_type === "llm" && item.provider_name !== "local_dev" && (() => {
                  const live = models[item.provider_name];
                  const options: string[] = Array.from(
                    new Set([item.model, ...(live?.list?.length ? live.list : item.suggested_models || [])].filter(Boolean)),
                  );
                  return (
                    <div className="space-y-2">
                      <div className="flex gap-2 items-center">
                        <label className="text-xs text-[var(--text-muted)] whitespace-nowrap">Model</label>
                        <select
                          className="cc-input font-mono text-xs"
                          value={item.model}
                          onFocus={() => item.has_secret && item.lists_models && !live && loadModels(item.provider_name)}
                          onMouseDown={() => item.has_secret && item.lists_models && !live && loadModels(item.provider_name)}
                          onChange={(e) => {
                            if (e.target.value === "__other__") {
                              const typed = window.prompt(`Model name for ${item.display_name}`, item.model)?.trim();
                              if (typed) saveModel(item, typed);
                            } else saveModel(item, e.target.value);
                          }}
                        >
                          {live?.loading && <option disabled>Loading models from your key…</option>}
                          {options.map((m) => (
                            <option key={m} value={m}>
                              {m}
                            </option>
                          ))}
                          <option value="__other__">Other…</option>
                        </select>
                        {item.has_secret && (
                          <button
                            type="button"
                            onClick={() => testKey(item.provider_name)}
                            className="px-3 py-1.5 rounded-lg border border-[var(--border-subtle)] text-xs font-semibold whitespace-nowrap"
                          >
                            {tests[item.provider_name] === "running" ? "Testing…" : "Test"}
                          </button>
                        )}
                      </div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {item.has_secret
                          ? live?.list?.length
                            ? `${live.list.length} models available to this key.`
                            : "Open the list to load every model this key can use."
                          : "Suggested models. Save a key to see every model your account can use."}
                      </div>
                      {live?.error && <div className="text-xs text-amber-500">{live.error}</div>}
                      {tests[item.provider_name] && tests[item.provider_name] !== "running" && (
                        <div className={`text-xs ${(tests[item.provider_name] as any).ok ? "text-emerald-500" : "text-red-500"}`}>
                          {(tests[item.provider_name] as any).message}
                        </div>
                      )}
                    </div>
                  );
                })()}

                {item.provider_name !== "local_dev" && (
                  <div className="flex gap-2">
                    <input
                      type="password"
                      className="cc-input"
                      placeholder={
                        item.masked_secret ? `Saved (${item.masked_secret}) — enter new to rotate` : "Enter API Key / Token"
                      }
                      value={secrets[item.provider_name] || ""}
                      onChange={(e) =>
                        setSecrets((p) => ({ ...p, [item.provider_name]: e.target.value }))
                      }
                    />
                    <button
                      type="button"
                      onClick={() => saveIntegration(item)}
                      className="px-3 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-semibold whitespace-nowrap"
                    >
                      Save Key
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      </AppShell>
    </AuthGate>
  );
}
