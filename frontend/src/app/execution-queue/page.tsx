"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Cpu, Pause, Play, RotateCcw } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function ExecutionQueuePage() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);

  const tasks = useQuery({
    queryKey: ["tasks", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/execution-queue`),
    enabled: !!activeProjectId,
  });

  const detailId = selectedTaskId || tasks.data?.[0]?.id || null;
  const detail = useQuery({
    queryKey: ["task-detail", detailId],
    queryFn: () => apiFetch<Record<string, any>>(`/execution-tasks/${detailId}`),
    enabled: !!detailId,
  });

  async function taskAction(id: string, action: string, body?: Record<string, unknown>) {
    await apiFetch(`/execution-tasks/${id}/${action}`, {
      method: "POST",
      body: body ? JSON.stringify(body) : undefined,
    });
    qc.invalidateQueries({ queryKey: ["tasks"] });
    qc.invalidateQueries({ queryKey: ["task-detail", id] });
    qc.invalidateQueries({ queryKey: ["pull-requests"] });
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <Cpu className="w-5 h-5 text-blue-500" />
              Central Coding Agent Execution Queue
            </h1>
            <p className="text-sm text-[var(--text-muted)]">
              Only approved Decision Records enter this queue. Execution runs in isolated Git branches/worktrees with automated pytest & security gates.
            </p>
          </div>

          <div className="cc-card p-4">
            <div className="cc-table-wrap">
              <table className="cc-table">
                <thead>
                  <tr>
                    <th scope="col">Decision</th>
                    <th scope="col">Agent & Mode</th>
                    <th scope="col">Stage</th>
                    <th scope="col">Progress</th>
                    <th scope="col">Validation</th>
                    <th scope="col">Status</th>
                    <th scope="col">Controls</th>
                  </tr>
                </thead>
                <tbody>
                  {(tasks.data || []).length === 0 ? (
                    <tr>
                      <td colSpan={7} className="text-center py-6 text-[var(--text-muted)]">
                        Queue empty. Approve a proposal or intent, then dispatch it from Decision History.
                      </td>
                    </tr>
                  ) : (
                    (tasks.data || []).map((t) => (
                      <tr
                        key={t.id}
                        onClick={() => setSelectedTaskId(t.id)}
                        className="cursor-pointer hover:bg-[var(--bg-muted)]"
                      >
                        <td className="font-semibold text-xs">{t.decision_code}</td>
                        <td className="text-xs">
                          <div>{t.assigned_agent}</div>
                          <div className="text-[var(--text-muted)]">{t.execution_mode}</div>
                        </td>
                        <td className="text-xs font-mono">{t.current_stage}</td>
                        <td className="text-xs">{t.progress}%</td>
                        <td>
                          <StatusBadge value={t.validation_status} />
                        </td>
                        <td>
                          <StatusBadge value={t.status} />
                        </td>
                        <td className="whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                          <div className="flex gap-1">
                            {["Queued", "Ready", "Blocked"].includes(t.status) && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => taskAction(t.id, "run")}
                                  className="p-1.5 rounded bg-blue-600 text-white"
                                  title="Run Central Agent"
                                >
                                  <Play className="w-3 h-3" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => taskAction(t.id, "pause")}
                                  className="p-1.5 rounded border border-[var(--border-subtle)]"
                                  title="Pause"
                                >
                                  <Pause className="w-3 h-3" />
                                </button>
                              </>
                            )}
                            {t.status === "Paused" && (
                              <button
                                type="button"
                                onClick={() => taskAction(t.id, "resume")}
                                className="px-2 py-1 rounded bg-blue-600 text-white text-xs"
                              >
                                Resume
                              </button>
                            )}
                            {t.status === "Failed" && (
                              <button
                                type="button"
                                onClick={() => taskAction(t.id, "retry")}
                                className="p-1.5 rounded bg-amber-600 text-white"
                                title="Retry"
                              >
                                <RotateCcw className="w-3 h-3" />
                              </button>
                            )}
                            {!["Completed", "Merged", "Cancelled"].includes(t.status) && (
                              <button
                                type="button"
                                onClick={() => taskAction(t.id, "cancel")}
                                className="p-1.5 rounded border border-rose-500/40 text-rose-500"
                                title="Cancel"
                              >
                                <Ban className="w-3 h-3" />
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {detail.data && (
            <div className="grid lg:grid-cols-2 gap-5">
              <div className="cc-card p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">
                    Validation Checks & Agent Logs ({detail.data.decision_code})
                  </h2>
                  {detail.data.pull_request_id && (
                    <Link
                      href="/repository"
                      className="text-xs text-blue-600 dark:text-blue-400 font-semibold hover:underline"
                    >
                      Inspect PR #{detail.data.pull_request_number}
                    </Link>
                  )}
                </div>
                <div className="space-y-2">
                  {(detail.data.validation_results || []).map((vr: Record<string, any>, i: number) => (
                    <div key={i} className="p-2.5 rounded-lg border border-[var(--border-subtle)] text-xs">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold">{vr.check_name}</span>
                        <StatusBadge value={vr.status} />
                      </div>
                      <pre className="mt-1 text-[11px] text-[var(--text-muted)] whitespace-pre-wrap">{vr.output}</pre>
                    </div>
                  ))}
                </div>
                <div className="space-y-1 max-h-48 overflow-y-auto pt-2 border-t border-[var(--border-subtle)]">
                  {(detail.data.logs || []).map((l: Record<string, any>, i: number) => (
                    <div key={i} className="text-[11px] font-mono">
                      <span className="text-[var(--text-muted)]">[{l.stage}]</span> {l.message}
                    </div>
                  ))}
                </div>
              </div>

              <div className="cc-card p-4 space-y-3">
                <h2 className="text-sm font-semibold">Code Changes & Diffs</h2>
                {(detail.data.code_changes || []).map((ch: Record<string, any>, i: number) => (
                  <div key={i} className="space-y-1">
                    <div className="text-xs font-mono font-semibold flex items-center justify-between">
                      <span>{ch.file_path}</span>
                      <span className="text-emerald-600 dark:text-emerald-400">+{ch.lines_added}</span>
                    </div>
                    <pre className="text-[11px] p-2.5 rounded cc-muted overflow-x-auto max-h-48">
                      {ch.diff_text}
                    </pre>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </AppShell>
    </AuthGate>
  );
}
