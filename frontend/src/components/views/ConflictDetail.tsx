"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeftRight, Check, ChevronRight, Sparkles } from "lucide-react";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

type Rec = Record<string, any>;

function when(iso: string) {
  try {
    return new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  } catch {
    return iso;
  }
}

/** A conflict as one decision: a short question, the AI's options (each with what happens if picked), the AI's
 *  recommendation, and one tap to vote. Background (history, prompts, analysis) folds open below. */
export function ConflictDetail({ c }: { c: Rec }) {
  const qc = useQueryClient();
  const me = useAppStore((s) => s.user);
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(null);

  const prop: Rec | undefined = c.proposals?.[0];
  const history: Rec[] = c.reversal_history || [];
  const isDirection = c.conflict_category === "Direction Conflict" || history.length > 0;
  const open = prop && !["Approved", "Rejected", "Superseded"].includes(prop.status);
  const votes: Rec[] = prop?.approvals || [];
  const myVote = votes.find((a) => a.user_id === me?.id);
  const people: Rec[] = Array.from(
    new Map((c.sides || []).filter((s: Rec) => s.contributor).map((s: Rec) => [s.contributor.id, s.contributor])).values(),
  ) as Rec[];
  const waitingOn = people.filter((p) => !votes.some((a) => a.user_id === p.id));
  const myKey = myVote?.decision_choice === "approve" ? myVote.selected_option_key : null;
  const choice = picked ?? myKey;
  const split = new Set(votes.filter((a) => a.decision_choice === "approve").map((a) => a.selected_option_key)).size > 1;

  async function vote(action: "approve" | "reject", optionKey?: string) {
    if (!prop) return;
    setBusy(optionKey || action);
    setFeedback("");
    try {
      const res = await apiFetch<Rec>(`/proposals/${prop.id}/${action}`, {
        method: "POST",
        body: JSON.stringify({
          selected_option_key: optionKey,
          comment: action === "approve" ? `Chose option ${optionKey}` : "None of these options work",
        }),
      });
      setPicked(null);
      if (res.decision) {
        setFeedback(`Decided: ${res.decision.decision_code}.`);
      } else if (action === "reject") {
        setFeedback("Recorded.");
      } else {
        const e = res.evaluation || {};
        setFeedback(
          e.split
            ? `Votes split (${Object.entries(e.votes_by_option || {}).map(([k, n]) => `${k}: ${n}`).join(", ")}).`
            : `${e.approval_count ?? "?"}/${e.min_approvals ?? "?"} votes` +
                (e.missing_stakeholders?.length ? `, waiting on ${e.missing_stakeholders.length} more.` : "."),
        );
      }
      ["conflicts", "decisions", "intents"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
      qc.invalidateQueries({ queryKey: ["conflict", c.id] });
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "Vote failed");
    } finally {
      setBusy(null);
    }
  }

  const closed = ["Resolved", "Dismissed", "Deferred"].includes(c.status);

  async function reopen() {
    setBusy("reopen");
    setFeedback("");
    try {
      await apiFetch(`/conflicts/${c.id}/reopen`, { method: "POST", body: JSON.stringify({}) });
      setFeedback("Reopened. The earlier decision no longer applies; everyone votes again.");
      ["conflicts", "decisions", "intents", "discussions"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
      qc.invalidateQueries({ queryKey: ["conflict", c.id] });
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "Could not reopen");
    } finally {
      setBusy(null);
    }
  }

  const question = isDirection
    ? `${c.topic}: which way?`
    : c.topic;

  return (
    <div className="cc-card p-5 space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-bold px-2 py-0.5 rounded bg-rose-500/10 text-rose-600 dark:text-rose-400">
          {c.conflict_code}
        </span>
        <StatusBadge value={c.status} />
        {closed && (
          <button
            type="button"
            onClick={reopen}
            disabled={busy !== null}
            className="ml-auto text-xs font-semibold px-3 py-1 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] disabled:opacity-50"
          >
            {busy === "reopen" ? "Reopening…" : "Reopen conflict"}
          </button>
        )}
        {isDirection && (
          <span className="inline-flex items-center gap-1 text-[10px] font-semibold px-2 py-0.5 rounded bg-amber-500/15 text-amber-700 dark:text-amber-400">
            <ArrowLeftRight className="w-3 h-3" />
            Flipped {Math.max(history.length - 1, 0)}×
          </span>
        )}
      </div>

      {/* The decision */}
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-muted)]/40 p-4 space-y-3">
        <h2 className="text-base font-semibold leading-snug">{question}</h2>
        {c.analysis?.summary && <p className="text-xs text-[var(--text-muted)]">{c.analysis.summary}</p>}

        {prop ? (
          <div className="space-y-2">
            {prop.options.map((opt: Rec) => {
              const voters = votes.filter((a) => a.decision_choice === "approve" && a.selected_option_key === opt.option_key);
              const mine = choice === opt.option_key;
              const chosen = !open && prop.status === "Approved" && prop.selected_option_key === opt.option_key;
              return (
                <button
                  key={opt.id}
                  type="button"
                  disabled={!open || busy !== null}
                  onClick={() => setPicked(opt.option_key)}
                  className={`w-full text-left flex items-start gap-3 p-3 rounded-lg border transition disabled:cursor-default ${
                    mine || chosen
                      ? "border-blue-500 bg-blue-500/5 ring-1 ring-blue-500"
                      : "border-[var(--border-subtle)] bg-[var(--bg-card,transparent)] enabled:hover:bg-[var(--bg-muted)]"
                  }`}
                >
                  <span className="shrink-0 w-7 h-7 rounded-md bg-[var(--bg-muted)] border border-[var(--border-subtle)] flex items-center justify-center text-xs font-bold">
                    {opt.option_key}
                  </span>
                  <span className="flex-1 min-w-0">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold">{opt.title}</span>
                      {opt.is_recommended && (
                        <span className="text-[10px] font-bold px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                          AI recommends
                        </span>
                      )}
                    </span>
                    <span className="block text-xs text-[var(--text-muted)] mt-0.5">{opt.description}</span>
                    {voters.length > 0 && (
                      <span className="block text-[11px] text-blue-600 dark:text-blue-400 mt-1">
                        {voters.map((v) => v.full_name || v.username).join(", ")}
                      </span>
                    )}
                  </span>
                  {(mine || chosen) && <Check className="w-4 h-4 text-blue-500 shrink-0 mt-1.5" />}
                </button>
              );
            })}
            {prop.reasoning && (
              <p className="text-xs text-[var(--text-muted)] flex gap-1.5">
                <Sparkles className="w-3.5 h-3.5 text-emerald-500 shrink-0 mt-0.5" />
                <span>
                  {prop.reasoning}
                </span>
              </p>
            )}
            {open && (
              <div className="flex flex-wrap items-center justify-end gap-3 pt-1">
                {myKey && (
                  <span className="text-[11px] text-[var(--text-muted)]">
                    Your vote: option {myKey}
                  </span>
                )}
                <button
                  type="button"
                  disabled={!choice || choice === myKey || busy !== null}
                  onClick={() => choice && vote("approve", choice)}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 disabled:opacity-40 disabled:hover:bg-blue-600 text-white text-xs font-semibold"
                >
                  <Check className="w-3.5 h-3.5" />
                  {busy ? "Submitting…" : !choice ? "Pick an option" : myKey && choice !== myKey ? `Change to ${choice}` : myKey ? "Voted" : `Vote ${choice}`}
                </button>
              </div>
            )}
            {open && split && (
              <p className="text-[11px] p-2 rounded border border-amber-500/40 bg-amber-500/10">
                Votes split. Change yours anytime.
              </p>
            )}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] text-[var(--text-muted)]">
              <span>
                {open
                  ? waitingOn.length
                    ? `Waiting on ${waitingOn.map((p) => p.full_name || p.username).join(", ")}`
                    : "Everyone voted."
                  : ""}
              </span>
              {open && (
                <button type="button" onClick={() => vote("reject")} disabled={busy !== null} className="underline hover:text-rose-500">
                  None of these work
                </button>
              )}
            </div>
            {feedback && (
              <div className="p-2.5 rounded-md bg-blue-500/10 border border-blue-500/30 text-xs">{feedback}</div>
            )}
          </div>
        ) : (
          <p className="text-xs p-2 rounded border border-amber-500/40 bg-amber-500/10">
            {c.status === "Needs Clarification"
              ? "Low confidence; nothing blocked. Clarify below."
              : "No options yet."}
          </p>
        )}
      </div>

      {/* Background */}
      <details className="group" open={!prop}>
        <summary className="cursor-pointer list-none flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
          <ChevronRight className="w-3.5 h-3.5 transition group-open:rotate-90" />
          Background
        </summary>
        <div className="mt-3 space-y-4">
          {history.length > 0 && (
            <div>
              <h3 className="text-xs font-semibold mb-2">History</h3>
              <ol className="relative border-l border-[var(--border-subtle)] ml-2 space-y-3">
                {history.map((h, i) => (
                  <li key={i} className="ml-4">
                    <span className="absolute -left-[5px] mt-1.5 w-2.5 h-2.5 rounded-full bg-amber-500" />
                    <div className="text-xs">
                      <strong>{h.who}</strong>{" "}
                      <span className="text-[var(--text-muted)]">
                        · {when(h.at)} · {i === 0 ? "original change, merged" : h.merged ? "undid it, merged" : "undid it again, paused"}
                      </span>
                    </div>
                    <p className="text-xs">&ldquo;{h.request}&rdquo;</p>
                  </li>
                ))}
              </ol>
            </div>
          )}

          <div>
            <h3 className="text-xs font-semibold mb-2">Requests ({c.sides.length})</h3>
            <div className="grid sm:grid-cols-2 gap-3">
              {c.sides.map((s: Rec) => (
                <div key={s.intent_id} className="p-3 rounded-lg cc-muted border border-[var(--border-subtle)]">
                  <div className="flex items-center gap-2 mb-1.5">
                    <span
                      className="w-5 h-5 rounded-full text-white text-[10px] font-bold flex items-center justify-center"
                      style={{ backgroundColor: s.contributor?.avatar_color || "#2563eb" }}
                    >
                      {s.contributor?.full_name?.[0] || "?"}
                    </span>
                    <span className="text-xs font-semibold">{s.contributor?.full_name}</span>
                    <span className="text-[10px] text-[var(--text-muted)]">{s.status === "Completed" ? "merged" : s.status}</span>
                  </div>
                  <p className="text-xs">&ldquo;{s.original_prompt}&rdquo;</p>
                </div>
              ))}
            </div>
          </div>

          {c.analysis && (
            <div className="p-4 rounded-lg border border-blue-500/30 bg-blue-500/5 space-y-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold flex items-center gap-1.5 text-blue-600 dark:text-blue-400">
                  <Sparkles className="w-4 h-4" />
                  AI analysis
                </span>
                <span className="text-[var(--text-muted)]">
                  Confidence {Math.round(c.analysis.confidence_score * 100)}% · {c.analysis.provider_used}
                </span>
              </div>
              {c.analysis.actual_disagreement && (
                <p><strong>Disagreement:</strong> {c.analysis.actual_disagreement}</p>
              )}
              {c.analysis.factual_vs_preference && (
                <p><strong>Fact or preference:</strong> {c.analysis.factual_vs_preference}</p>
              )}
              {c.analysis.recommended_resolution && (
                <p><strong>Suggestion:</strong> {c.analysis.recommended_resolution}</p>
              )}
              {(c.analysis.missing_information || []).length > 0 && (
                <div>
                  <strong>Missing:</strong>
                  <ul className="list-disc ml-5">
                    {c.analysis.missing_information.map((m: string, i: number) => (
                      <li key={i}>{m}</li>
                    ))}
                  </ul>
                </div>
              )}
              {c.analysis.fallback_reason && (
                <p className="text-amber-600 dark:text-amber-400">
                  Offline fallback: {c.analysis.fallback_reason}
                </p>
              )}
            </div>
          )}

          {prop && prop.options.some((o: Rec) => (o.pros || []).length || (o.cons || []).length) && (
            <div className="space-y-2">
              <h3 className="text-xs font-semibold">Trade-offs</h3>
              {prop.options.map((o: Rec) => (
                <div key={o.id} className="text-[11px]">
                  <strong>{o.option_key}. {o.title}</strong>
                  {(o.pros || []).length > 0 && (
                    <div className="text-emerald-600 dark:text-emerald-400">+ {o.pros.join(" · ")}</div>
                  )}
                  {(o.cons || []).length > 0 && (
                    <div className="text-amber-600 dark:text-amber-400">− {o.cons.join(" · ")}</div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </details>
    </div>
  );
}
