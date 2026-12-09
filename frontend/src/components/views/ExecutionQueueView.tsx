"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Cpu, Pause, Play, RotateCcw } from "lucide-react";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function ExecutionQueueView() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null);

  const tasks = useQuery({
    queryKey: ["tasks", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/execution-queue`),
    enabled: !!activeProjectId,
    // The background worker advances tasks on its own; refresh while anything is in flight.
    refetchInterval: (q) => ((q.state.data || []).some((t) => ["Queued", "Ready", "Preparing", "Implementing", "Testing", "Reviewing"].includes(t.status)) ? 2500 : false),
  });

  const detailId = selectedTaskId || tasks.data?.[0]?.id || null;
  const detail = useQuery({
    queryKey: ["task-detail", detailId],
    queryFn: () => apiFetch<Record<string, any>>(`/execution-tasks/${detailId}`),
    enabled: !!detailId,
    refetchInterval: (q) => (["Queued", "Ready", "Preparing", "Implementing", "Testing", "Reviewing"].includes(q.state.data?.status) ? 2500 : false),
  });

  const [actionError, setActionError] = useState<string | null>(null);

  async function resolveWithAgent(id: string) {
    setActionError(null);
    try {
      const res = await apiFetch<{ session: { id: string } }>(`/execution-tasks/${id}/resolve-with-agent`, { method: "POST" });
      window.location.href = `/prompts?tab=sessions&session=${res.session.id}`;
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    }
  }

  async function taskAction(id: string, action: string, body?: Record<string, unknown>) {
    setActionError(null);
    try {
      await apiFetch(`/execution-tasks/${id}/${action}`, {
        method: "POST",
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    }
    qc.invalidateQueries({ queryKey: ["tasks"] });
    qc.invalidateQueries({ queryKey: ["task-detail", id] });
    qc.invalidateQueries({ queryKey: ["pull-requests"] });
  }

  return (
    <>
        <div className="space-y-6">
          <div>
            <h2 className="text-base font-semibold flex items-center gap-2">
              <Cpu className="w-5 h-5 text-blue-500" />
              Central Coding Agent Execution Queue
            </h2>
            <p className="text-sm text-[var(--text-muted)]">
              Only approved Decision Records enter this queue. A background worker picks tasks up automatically (priority or FIFO),
              each in its own Git worktree, followed by tests, security checks and an advisory AI review.
            </p>
          </div>

          {actionError && (
            <div role="alert" className="p-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-xs text-rose-600 dark:text-rose-400">
              {actionError}
            </div>
          )}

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
                        <td className="text-xs font-mono">
                          {t.current_stage}
                          {t.error_details && (
                            <div className="font-sans text-rose-600 dark:text-rose-400 max-w-[18rem] truncate" title={t.error_details}>
                              {t.error_details}
                            </div>
                          )}
                        </td>
                        <td className="text-xs">{t.progress}%</td>
                        <td>
                          <StatusBadge value={t.validation_status} />
                          {t.validation_run_type === "pre_merge" && (
                            <div className="text-[10px] text-[var(--text-muted)] mt-0.5">pre-merge re-check</div>
                          )}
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
                            {t.current_stage === "git_merge_conflict" && t.assigned_agent === "agent_session" && (
                              <button
                                type="button"
                                onClick={() => resolveWithAgent(t.id)}
                                className="px-2 py-1 rounded bg-amber-600 text-white text-xs whitespace-nowrap"
                                title="Send the change back to its agent session: it moves onto the latest branch and the agent redoes it"
                              >
                                Resolve with agent
                              </button>
                            )}
                            {["Failed", "Requires Human Input"].includes(t.status) && !(t.current_stage === "git_merge_conflict" && t.assigned_agent === "agent_session") ? (
                              <button
                                type="button"
                                onClick={() => taskAction(t.id, "retry")}
                                className="p-1.5 rounded bg-amber-600 text-white"
                                title="Retry"
                              >
                                <RotateCcw className="w-3 h-3" />
                              </button>
                            ) : null}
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
                      href="/execution?tab=prs"
                      className="text-xs text-blue-600 dark:text-blue-400 font-semibold hover:underline"
                    >
                      Inspect PR #{detail.data.pull_request_number}
                    </Link>
                  )}
                </div>
                {detail.data.error_details && (
                  <div className="p-2.5 rounded-lg border border-rose-500/40 bg-rose-500/10 text-xs whitespace-pre-wrap">
                    {detail.data.error_details}
                  </div>
                )}
                {(detail.data.validation_runs || []).length > 0 && (
                  <div className="text-xs space-y-1">
                    <div className="font-semibold">Validation runs</div>
                    {(detail.data.validation_runs || []).map((v: Record<string, any>) => (
                      <div key={v.id} className="flex items-center gap-2">
                        <StatusBadge value={v.status} />
                        <span>{v.run_type === "pre_merge" ? "Pre-merge (after integrating latest main)" : "Task branch"}</span>
                        <span className="text-[var(--text-muted)]">
                          {v.passed_checks}/{v.total_checks} passed · {String(v.target_commit_sha || "").slice(0, 8)}
                        </span>
                      </div>
                    ))}
                    <div className="pt-1 text-[var(--text-muted)]">Latest run&apos;s checks:</div>
                  </div>
                )}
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
                <h2 className="text-sm font-semibold">Agent Runs</h2>
                <div className="space-y-1 text-xs">
                  {(detail.data.agent_runs || []).map((r: Record<string, any>, i: number) => (
                    <div key={i} className="flex flex-wrap items-center gap-2">
                      <StatusBadge value={r.status} />
                      <span className="font-semibold">{r.role}</span>
                      <span className="text-[var(--text-muted)]">
                        {r.provider} · {r.model_name}
                        {r.tokens ? ` · ${r.tokens} tokens · US$ ${Number(r.cost_usd || 0).toFixed(4)}` : ""}
                      </span>
                      {r.error_message && <span className="w-full text-rose-600 dark:text-rose-400">{r.error_message}</span>}
                    </div>
                  ))}
                </div>
                <h2 className="text-sm font-semibold pt-2 border-t border-[var(--border-subtle)]">Code Changes & Diffs (from git)</h2>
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
    </>
  );
}
