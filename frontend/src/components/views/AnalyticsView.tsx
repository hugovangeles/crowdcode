"use client";

import { useQuery } from "@tanstack/react-query";
import { BarChart3 } from "lucide-react";
import { ThrashHotspots } from "@/components/ThrashHotspots";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function AnalyticsView() {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const analytics = useQuery({
    queryKey: ["analytics", activeProjectId],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}/analytics`),
    enabled: !!activeProjectId,
  });

  const data = analytics.data;
  const shift = useQuery({
    queryKey: ["shift-left", activeProjectId],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}/shift-left`),
    enabled: !!activeProjectId,
  });
  const sl = shift.data;
  const stageLabels: Record<string, string> = {
    L0: "L0 Draft",
    L1: "L1 Intent submit",
    L2: "L2 Footprint",
    L3: "L3 Plan",
    L4: "L4 Executing",
    L5: "L5 Merge",
  };
  const maxStage = sl ? Math.max(1, ...Object.values(sl.conflicts_by_stage as Record<string, number>)) : 1;

  return (
    <>
        <div className="space-y-6">
          <div>
            <h2 className="text-base font-semibold flex items-center gap-2">
              <BarChart3 className="w-5 h-5 text-blue-500" />
              Engineering & Collaboration Analytics
            </h2>
            <p className="text-sm text-[var(--text-muted)]">
              Explicitly separates measured actual telemetry from calculated ratios and AI-generated estimates.
            </p>
          </div>

          <ThrashHotspots />

          {sl && (
            <div className="cc-card p-5 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">Shift-left: where conflicts are caught</h2>
                <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 font-semibold">
                  ACTUAL TELEMETRY
                </span>
              </div>
              <div className="grid md:grid-cols-[1fr_16rem] gap-5">
                <div className="space-y-1.5">
                  {Object.entries(sl.conflicts_by_stage as Record<string, number>).map(([stage, n]) => (
                    <div key={stage} className="flex items-center gap-2 text-xs">
                      <span className="w-28 shrink-0 text-[var(--text-muted)]">{stageLabels[stage] || stage}</span>
                      <div className="flex-1 h-3 rounded bg-[var(--bg-muted)] overflow-hidden">
                        <div
                          className={`h-full ${stage === "L5" ? "bg-rose-500" : stage === "L4" ? "bg-amber-500" : "bg-blue-500"}`}
                          style={{ width: `${(n / maxStage) * 100}%` }}
                        />
                      </div>
                      <span className="w-6 text-right font-semibold tabular-nums">{n}</span>
                    </div>
                  ))}
                </div>
                <div className="text-xs space-y-1.5">
                  <div>
                    Caught before code (L0–L3):{" "}
                    <strong>{sl.shift_left_ratio === null ? "no conflicts yet" : `${Math.round(sl.shift_left_ratio * 100)}%`}</strong>
                  </div>
                  <div>Merge-time git conflicts: <strong>{sl.merge_conflicts}</strong></div>
                  <div>Resource conflicts (from footprints): <strong>{sl.resource_conflicts}</strong></div>
                  <div className="pt-1.5 border-t border-[var(--border-subtle)]">
                    AI cost per intent: median <strong>{sl.ai_cost_per_intent_ntd.median} NTD</strong>, max{" "}
                    <strong>{sl.ai_cost_per_intent_ntd.max} NTD</strong> (budget {sl.ai_cost_per_intent_ntd.budget} NTD,{" "}
                    {sl.ai_cost_per_intent_ntd.intents_at_budget} at budget)
                  </div>
                  <div className="text-[var(--text-muted)]">Sensitivity: {sl.conflict_sensitivity}</div>
                </div>
              </div>
            </div>
          )}

          {data && (
            <div className="grid md:grid-cols-2 gap-5">
              <div className="cc-card p-5 space-y-2">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">Collaboration Metrics</h2>
                  <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 font-semibold">
                    ACTUAL TELEMETRY
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-3 text-xs pt-2">
                  <div>Total Intents: <strong>{data.collaboration_metrics.total_intents}</strong></div>
                  <div>Conflicts Detected: <strong>{data.collaboration_metrics.conflicts_detected}</strong></div>
                  <div>Conflicts Resolved: <strong>{data.collaboration_metrics.conflicts_resolved}</strong></div>
                  <div>Approved Decisions: <strong>{data.collaboration_metrics.approved_decisions}</strong></div>
                  <div>Avg Resolution Time: <strong>{data.collaboration_metrics.avg_resolution_seconds}s</strong></div>
                </div>
                <div className="pt-2 border-t border-[var(--border-subtle)] text-xs">
                  <span className="font-semibold">Intents by Contributor:</span>{" "}
                  {Object.entries(data.collaboration_metrics.intents_per_contributor || {})
                    .map(([k, v]) => `${k} (${v})`)
                    .join(", ") || "None"}
                </div>
              </div>

              <div className="cc-card p-5 space-y-2">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">Engineering & Validation Metrics</h2>
                  <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 font-semibold">
                    ACTUAL TELEMETRY
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-3 text-xs pt-2">
                  <div>Execution Tasks: <strong>{data.engineering_metrics.total_execution_tasks}</strong></div>
                  <div>Completed Tasks: <strong>{data.engineering_metrics.completed_tasks}</strong></div>
                  <div>PRs Opened: <strong>{data.engineering_metrics.pull_requests_opened}</strong></div>
                  <div>PRs Merged: <strong>{data.engineering_metrics.pull_requests_merged}</strong></div>
                  <div>Test Failure Rate: <strong>{data.engineering_metrics.test_failure_rate_pct}%</strong></div>
                  <div>Merge Conflicts: <strong>{data.engineering_metrics.merge_conflicts}</strong></div>
                </div>
              </div>

              <div className="cc-card p-5 space-y-2">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">AI Orchestration Metrics</h2>
                  <span className="text-[10px] px-2 py-0.5 rounded bg-blue-500/15 text-blue-600 dark:text-blue-400 font-semibold">
                    MEASURED + CONFIDENCE
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-3 text-xs pt-2">
                  <div>Tokens Consumed: <strong>{data.ai_metrics.total_tokens_consumed}</strong></div>
                  <div>AI Cost (USD): <strong>${data.ai_metrics.total_ai_cost_usd}</strong></div>
                  <div>Clarifications Requested: <strong>{data.ai_metrics.clarifications_requested}</strong></div>
                  <div>Avg Conflict Confidence: <strong>{Math.round(data.ai_metrics.avg_conflict_confidence * 100)}%</strong></div>
                  <div>AI Calls: <strong>{data.ai_metrics.ai_calls}</strong></div>
                  <div>External LLM Calls: <strong>{data.ai_metrics.external_llm_calls}</strong></div>
                  <div>Fallbacks to Offline Engine: <strong>{data.ai_metrics.fallback_calls}</strong></div>
                  <div>Avg LLM Latency: <strong>{data.ai_metrics.avg_llm_latency_ms} ms</strong></div>
                </div>
                {Object.keys(data.ai_metrics.usage_by_agent_role || {}).length > 0 && (
                  <div className="cc-table-wrap pt-2">
                    <table className="cc-table text-xs">
                      <thead>
                        <tr>
                          <th scope="col">Agent role</th>
                          <th scope="col">Calls</th>
                          <th scope="col">Tokens</th>
                          <th scope="col">Fallbacks</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(data.ai_metrics.usage_by_agent_role as Record<string, any>).map(([role, u]) => (
                          <tr key={role}>
                            <td>{role}</td>
                            <td>{u.calls}</td>
                            <td>{u.tokens}</td>
                            <td>{u.fallbacks}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <p className="text-[11px] text-[var(--text-muted)]">{data.ai_metrics.token_note}</p>
              </div>

              <div className="cc-card p-5 space-y-2">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">Productivity Impact</h2>
                  <span className="text-[10px] px-2 py-0.5 rounded bg-amber-500/15 text-amber-600 dark:text-amber-400 font-semibold">
                    CALCULATED + AI ESTIMATE
                  </span>
                </div>
                <div className="text-xs space-y-2 pt-2">
                  <div>
                    Intent Completion Rate (Calculated):{" "}
                    <strong>{data.productivity_metrics.intent_completion_rate_pct}%</strong>
                  </div>
                  <div className="p-2.5 rounded cc-muted">
                    <div>
                      Estimated Rework Saved:{" "}
                      <strong>{data.productivity_metrics.estimated_rework_hours_saved.value} hrs</strong>
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                      {data.productivity_metrics.estimated_rework_hours_saved.basis}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
    </>
  );
}
