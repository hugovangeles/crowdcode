"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, MessageSquare, Sparkles, X } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function ConflictsPage() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [selectedOptions, setSelectedOptions] = useState<Record<string, string>>({});
  const [voteFeedback, setVoteFeedback] = useState<Record<string, string>>({});

  const conflicts = useQuery({
    queryKey: ["conflicts", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/conflicts`),
    enabled: !!activeProjectId,
  });

  async function castVote(proposalId: string, action: "approve" | "reject", optionKey?: string) {
    setVoteFeedback((p) => ({ ...p, [proposalId]: "" }));
    try {
      const res = await apiFetch<Record<string, any>>(`/proposals/${proposalId}/${action}`, {
        method: "POST",
        body: JSON.stringify({
          selected_option_key: optionKey,
          comment: action === "approve" ? `Approved Option ${optionKey || "C"}` : "Needs revision",
        }),
      });
      const evalInfo = res.evaluation;
      if (res.decision) {
        setVoteFeedback((p) => ({
          ...p,
          [proposalId]: `Consensus Reached! Created ${res.decision.decision_code} — Ready for Central Agent Execution.`,
        }));
      } else {
        setVoteFeedback((p) => ({
          ...p,
          [proposalId]: `Vote recorded (${res.proposal_status}). Approvals: ${evalInfo.approval_count}/${evalInfo.min_approvals}. Remaining stakeholders: ${evalInfo.missing_stakeholders.length}`,
        }));
      }
      qc.invalidateQueries({ queryKey: ["conflicts"] });
      qc.invalidateQueries({ queryKey: ["decisions"] });
      qc.invalidateQueries({ queryKey: ["intents"] });
    } catch (err) {
      setVoteFeedback((p) => ({
        ...p,
        [proposalId]: err instanceof Error ? err.message : "Vote failed",
      }));
    }
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <AlertTriangle className="w-5 h-5 text-rose-500" />
              Semantic Conflict Center
            </h1>
            <p className="text-sm text-[var(--text-muted)]">
              Pre-implementation conflict detection across stakeholder intentions, evaluated with multi-option architectural trade-offs.
            </p>
          </div>

          {(conflicts.data || []).length === 0 ? (
            <div className="cc-card p-8 text-center text-sm text-[var(--text-muted)]">
              No semantic conflicts detected yet. Submit contradictory requirements (e.g. Ben vs. Jimmy) in the Intent Inbox to trigger analysis.
            </div>
          ) : (
            <div className="space-y-6">
              {(conflicts.data || []).map((c) => {
                const prop = c.proposals?.[0];
                const chosenKey =
                  (prop && selectedOptions[prop.id]) || prop?.selected_option_key || prop?.recommended_option_key || "C";

                return (
                  <div key={c.id} className="cc-card p-5 space-y-5">
                    <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-bold px-2 py-0.5 rounded bg-rose-500/10 text-rose-600 dark:text-rose-400">
                            {c.conflict_code}
                          </span>
                          <StatusBadge value={c.severity} />
                          <StatusBadge value={c.status} />
                        </div>
                        <h2 className="text-lg font-bold mt-2">{c.topic}</h2>
                        <p className="text-xs text-[var(--text-muted)]">{c.conflict_category}</p>
                      </div>
                      {c.room_id && (
                        <Link
                          href={`/discussions?room=${c.room_id}`}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-xs font-semibold"
                        >
                          <MessageSquare className="w-3.5 h-3.5" />
                          Open Discussion Room
                        </Link>
                      )}
                    </div>

                    {/* Stakeholder Sides */}
                    <div>
                      <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-2">
                        Conflicting Stakeholder Intentions ({c.sides.length})
                      </h3>
                      <div className="grid md:grid-cols-3 gap-3">
                        {c.sides.map((s: Record<string, any>) => (
                          <div key={s.intent_id} className="p-3 rounded-lg cc-muted border border-[var(--border-subtle)]">
                            <div className="flex items-center gap-2 mb-1.5">
                              <span
                                className="w-5 h-5 rounded-full text-white text-[10px] font-bold flex items-center justify-center"
                                style={{ backgroundColor: s.contributor?.avatar_color || "#2563eb" }}
                              >
                                {s.contributor?.full_name?.[0] || "?"}
                              </span>
                              <span className="text-xs font-semibold">{s.contributor?.full_name}</span>
                            </div>
                            <p className="text-xs">&ldquo;{s.original_prompt}&rdquo;</p>
                          </div>
                        ))}
                      </div>
                    </div>

                    {/* AI Analysis */}
                    {c.analysis && (
                      <div className="p-4 rounded-lg border border-blue-500/30 bg-blue-500/5 space-y-2 text-sm">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold flex items-center gap-1.5 text-blue-600 dark:text-blue-400">
                            <Sparkles className="w-4 h-4" />
                            AI Facilitator & Architect Analysis
                          </span>
                          <span className="text-xs text-[var(--text-muted)]">
                            Confidence: {Math.round(c.analysis.confidence_score * 100)}% • Provider: {c.analysis.provider_used}
                          </span>
                        </div>
                        <p className="text-xs leading-relaxed">{c.analysis.summary}</p>
                        <p className="text-xs text-[var(--text-muted)]">
                          <strong>Actual Disagreement:</strong> {c.analysis.actual_disagreement}
                        </p>
                        <p className="text-xs text-[var(--text-muted)]">
                          <strong>Recommended Resolution:</strong> {c.analysis.recommended_resolution}
                        </p>
                      </div>
                    )}

                    {/* Multi-Option Resolution Proposal */}
                    {prop && (
                      <div className="space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h3 className="text-sm font-semibold">
                            Resolution Proposal (v{prop.version}) — Select Architecture Option
                          </h3>
                          <StatusBadge value={prop.status} />
                        </div>
                        <div className="grid md:grid-cols-2 gap-3">
                          {prop.options.map((opt: Record<string, any>) => {
                            const selected = chosenKey === opt.option_key;
                            return (
                              <button
                                key={opt.id}
                                type="button"
                                onClick={() =>
                                  setSelectedOptions((prev) => ({ ...prev, [prop.id]: opt.option_key }))
                                }
                                className={`text-left p-3.5 rounded-lg border transition ${
                                  selected
                                    ? "border-blue-500 bg-blue-500/5 ring-1 ring-blue-500"
                                    : "border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                                }`}
                              >
                                <div className="flex items-center justify-between gap-2 mb-1">
                                  <span className="font-semibold text-sm">
                                    Option {opt.option_key}: {opt.title}
                                  </span>
                                  {opt.is_recommended && (
                                    <span className="text-[10px] font-bold px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                                      AI Recommended
                                    </span>
                                  )}
                                </div>
                                <p className="text-xs text-[var(--text-muted)] mb-2">{opt.description}</p>
                                <div className="text-[11px] space-y-1">
                                  <div className="text-emerald-600 dark:text-emerald-400">
                                    + {(opt.pros || []).join(" • ")}
                                  </div>
                                  <div className="text-amber-600 dark:text-amber-400">
                                    - {(opt.cons || []).join(" • ")}
                                  </div>
                                </div>
                              </button>
                            );
                          })}
                        </div>

                        <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
                          <div className="text-xs text-[var(--text-muted)]">
                            Recorded Votes:{" "}
                            {prop.approvals.length === 0
                              ? "None yet"
                              : prop.approvals
                                  .map((a: Record<string, any>) => `${a.full_name} (${a.decision_choice} ${a.selected_option_key})`)
                                  .join(", ")}
                          </div>
                          <div className="flex gap-2">
                            <button
                              type="button"
                              onClick={() => castVote(prop.id, "reject", chosenKey)}
                              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400 text-xs font-semibold hover:bg-rose-500/10"
                            >
                              <X className="w-3.5 h-3.5" />
                              Reject Proposal
                            </button>
                            <button
                              type="button"
                              onClick={() => castVote(prop.id, "approve", chosenKey)}
                              className="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold"
                            >
                              <Check className="w-3.5 h-3.5" />
                              Approve Option {chosenKey}
                            </button>
                          </div>
                        </div>
                        {voteFeedback[prop.id] && (
                          <div className="p-2.5 rounded-md bg-blue-500/10 border border-blue-500/30 text-xs">
                            {voteFeedback[prop.id]}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </AppShell>
    </AuthGate>
  );
}
