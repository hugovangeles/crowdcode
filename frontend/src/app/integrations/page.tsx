"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plug } from "lucide-react";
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

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <Plug className="w-5 h-5 text-blue-500" />
              External Integrations & Encrypted Secrets
            </h1>
            <p className="text-sm text-[var(--text-muted)]">
              API tokens are Fernet-encrypted at rest and never exposed in logs or frontend bundles. Missing keys honestly show Not Connected.
            </p>
          </div>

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
