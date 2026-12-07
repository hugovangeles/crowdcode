"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileCheck2, Play, RefreshCw } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { ModalDialog } from "@/components/ModalDialog";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function DecisionsPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [supersedeId, setSupersedeId] = useState<string | null>(null);
  const [newBehavior, setNewBehavior] = useState("");
  const [reason, setReason] = useState("");
  const [feedback, setFeedback] = useState("");

  const decisions = useQuery({
    queryKey: ["decisions", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/decisions`),
    enabled: !!activeProjectId,
  });

  async function dispatchExecution(decisionId: string, autoRun: boolean) {
    setFeedback("");
    try {
      const res = await apiFetch<Record<string, any>>(`/decisions/${decisionId}/execute`, {
        method: "POST",
        body: JSON.stringify({ priority: 90, auto_run: autoRun }),
      });
      qc.invalidateQueries({ queryKey: ["tasks"] });
      setFeedback(`Dispatched to Execution Queue (${res.task.status})`);
      if (autoRun) router.push("/execution-queue");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "Failed to dispatch");
    }
  }

  async function submitSupersede(e: React.FormEvent) {
    e.preventDefault();
    if (!supersedeId) return;
    await apiFetch(`/decisions/${supersedeId}/supersede`, {
      method: "POST",
      body: JSON.stringify({ final_agreed_behavior: newBehavior, reasons: reason }),
    });
    setSupersedeId(null);
    setNewBehavior("");
    setReason("");
    qc.invalidateQueries({ queryKey: ["decisions"] });
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <FileCheck2 className="w-5 h-5 text-emerald-500" />
              Immutable Decision History
            </h1>
            <p className="text-sm text-[var(--text-muted)]">
              Every approved Decision Record is versioned, never overwritten, and serves as the sole authorization for Central Agent coding.
            </p>
          </div>

          {feedback && (
            <div className="p-3 rounded-lg bg-blue-500/10 border border-blue-500/30 text-xs">{feedback}</div>
          )}

          {(decisions.data || []).length === 0 ? (
            <div className="cc-card p-8 text-center text-sm text-[var(--text-muted)]">
              No Decision Records yet. Reach stakeholder consensus in the Conflict Center or approve a Ready intent.
            </div>
          ) : (
            <div className="space-y-4">
              {(decisions.data || []).map((d) => (
                <div key={d.id} className="cc-card p-5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 text-xs font-bold">
                        {d.decision_code}
                      </span>
                      <StatusBadge value={d.status} />
                      <span className="text-xs text-[var(--text-muted)]">
                        State v{d.project_state_version} • Rev {d.version}
                      </span>
                    </div>
                    {d.status === "Approved" && (
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={() => setSupersedeId(d.id)}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs font-medium hover:bg-[var(--bg-muted)]"
                        >
                          <RefreshCw className="w-3.5 h-3.5" />
                          Supersede
                        </button>
                        <button
                          type="button"
                          onClick={() => dispatchExecution(d.id, true)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold"
                        >
                          <Play className="w-3.5 h-3.5" />
                          Execute via Central Coding Agent
                        </button>
                      </div>
                    )}
                  </div>

                  <p className="text-sm font-medium">{d.final_agreed_behavior}</p>
                  <p className="text-xs text-[var(--text-muted)]">Reasoning: {d.reasons}</p>

                  <div className="grid md:grid-cols-2 gap-3 text-xs pt-2 border-t border-[var(--border-subtle)]">
                    <div>
                      <span className="font-semibold">Approvers: </span>
                      {(d.approvers || [])
                        .map((a: Record<string, any>) => `${a.full_name || a.username} (${a.role})`)
                        .join(", ")}
                    </div>
                    <div>
                      <span className="font-semibold">Rejected Alternatives: </span>
                      {(d.rejected_alternatives || [])
                        .map((r: Record<string, any>) => `${r.option_key}: ${r.title}`)
                        .join("; ") || "None"}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}

          <ModalDialog
            open={!!supersedeId}
            onClose={() => setSupersedeId(null)}
            title="Supersede Decision (Preserves Historical Record)"
          >
            <form onSubmit={submitSupersede} className="space-y-3">
              <div>
                <label className="block text-xs font-medium mb-1">Updated Agreed Behavior</label>
                <textarea
                  className="cc-textarea"
                  rows={3}
                  required
                  value={newBehavior}
                  onChange={(e) => setNewBehavior(e.target.value)}
                />
              </div>
              <div>
                <label className="block text-xs font-medium mb-1">Reason for Superseding</label>
                <input
                  className="cc-input"
                  required
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setSupersedeId(null)}
                  className="px-3 py-1.5 rounded border border-[var(--border-subtle)] text-sm"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 rounded bg-blue-600 text-white text-sm font-semibold"
                >
                  Create New Decision Version
                </button>
              </div>
            </form>
          </ModalDialog>
        </div>
      </AppShell>
    </AuthGate>
  );
}
