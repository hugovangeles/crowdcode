"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Activity, GitCommit } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function ProjectStatePage() {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [layer, setLayer] = useState<
    "validated_state" | "implemented_state" | "approved_target_state" | "proposed_state"
  >("validated_state");
  const [compareFrom, setCompareFrom] = useState(1);
  const [compareTo, setCompareTo] = useState(2);
  const [diffResult, setDiffResult] = useState<Record<string, any> | null>(null);

  const stateQuery = useQuery({
    queryKey: ["project-state", activeProjectId],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}/state`),
    enabled: !!activeProjectId,
  });

  const versionsQuery = useQuery({
    queryKey: ["project-state-versions", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/state/versions`),
    enabled: !!activeProjectId,
  });

  async function runCompare() {
    if (!activeProjectId) return;
    const res = await apiFetch<Record<string, any>>(`/projects/${activeProjectId}/state/compare`, {
      method: "POST",
      body: JSON.stringify({ from_version: Number(compareFrom), to_version: Number(compareTo) }),
    });
    setDiffResult(res);
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-xl font-bold flex items-center gap-2">
                <Activity className="w-5 h-5 text-blue-500" />
                Canonical Project State Explorer
              </h1>
              <p className="text-sm text-[var(--text-muted)]">
                Versioned source of truth separating Proposed, Approved Target, Implemented, and Validated states.
              </p>
            </div>
            {stateQuery.data && (
              <span className="px-3 py-1 rounded-full text-xs font-bold bg-blue-500/15 text-blue-600 dark:text-blue-400">
                Current State Version: v{stateQuery.data.current_version}
              </span>
            )}
          </div>

          {/* Layer Tabs */}
          <div className="flex flex-wrap gap-2">
            {[
              { id: "validated_state", label: "4. Validated State" },
              { id: "implemented_state", label: "3. Implemented State" },
              { id: "approved_target_state", label: "2. Approved Target State" },
              { id: "proposed_state", label: "1. Proposed State" },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setLayer(t.id as typeof layer)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold border ${
                  layer === t.id
                    ? "bg-blue-600 text-white border-blue-600"
                    : "border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          <div className="grid lg:grid-cols-2 gap-5">
            <div className="cc-card p-4">
              <h2 className="text-sm font-semibold mb-2">Structured State Snapshot ({layer})</h2>
              <pre className="text-xs p-3 rounded-lg cc-muted overflow-x-auto max-h-[26rem]">
                {JSON.stringify(stateQuery.data?.[layer] || {}, null, 2)}
              </pre>
            </div>

            <div className="cc-card p-4 space-y-4">
              <h2 className="text-sm font-semibold">Version History & Provenance</h2>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="number"
                  min={1}
                  className="cc-input w-24"
                  value={compareFrom}
                  onChange={(e) => setCompareFrom(Number(e.target.value))}
                />
                <span className="text-xs text-[var(--text-muted)]">vs</span>
                <input
                  type="number"
                  min={1}
                  className="cc-input w-24"
                  value={compareTo}
                  onChange={(e) => setCompareTo(Number(e.target.value))}
                />
                <button
                  type="button"
                  onClick={runCompare}
                  className="px-3 py-1.5 rounded-md bg-blue-600 text-white text-xs font-semibold"
                >
                  Compare Versions
                </button>
              </div>

              {diffResult && (
                <pre className="text-xs p-3 rounded-lg border border-blue-500/30 bg-blue-500/5 overflow-x-auto max-h-44">
                  {JSON.stringify(diffResult, null, 2)}
                </pre>
              )}

              <div className="space-y-2 max-h-72 overflow-y-auto">
                {(versionsQuery.data || []).map((v) => (
                  <div key={v.id} className="p-2.5 rounded-lg border border-[var(--border-subtle)] text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold">v{v.version}</span>
                      <StatusBadge value={v.state_layer} />
                    </div>
                    <div className="mt-1 font-medium">{v.diff_summary}</div>
                    <div className="text-[11px] text-[var(--text-muted)] mt-0.5 flex items-center gap-2">
                      <span>{v.change_reason}</span>
                      {v.git_commit_sha && (
                        <span className="inline-flex items-center gap-1 font-mono">
                          <GitCommit className="w-3 h-3" />
                          {v.git_commit_sha.slice(0, 8)}
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      </AppShell>
    </AuthGate>
  );
}
