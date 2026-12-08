"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Footprints, HelpCircle, Search, Send, Sparkles } from "lucide-react";
import { FootprintPanel } from "@/components/FootprintPanel";
import { ModalDialog } from "@/components/ModalDialog";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

const SAMPLE_PROMPTS = [
  {
    label: "Ben (Sync Persist)",
    text: "All prediction results must be persisted in the database before the API returns success.",
    priority: "high",
  },
  {
    label: "Jimmy (Low Latency)",
    text: "The prediction API must not wait for database writes because low latency is essential.",
    priority: "high",
  },
  {
    label: "Bear (Durable Guarantee)",
    text: "Every successful API response must guarantee that prediction records are safely persisted.",
    priority: "high",
  },
];

export default function PromptsView() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const tutorialPrefill = useAppStore((s) => s.tutorialPrefill);
  const setTutorialPrefill = useAppStore((s) => s.setTutorialPrefill);
  const tutorialProjectId = useAppStore((s) => s.tutorialProjectId);
  const inTutorial = !!activeProjectId && activeProjectId === tutorialProjectId;
  const promptRef = useRef<HTMLTextAreaElement>(null);
  const [prompt, setPrompt] = useState("");
  const [title, setTitle] = useState("");
  const [priority, setPriority] = useState("high");
  const [modules, setModules] = useState("");
  const [criteria, setCriteria] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [searchQ, setSearchQ] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState("");
  const [clarifyTarget, setClarifyTarget] = useState<string | null>(null);
  const [clarifyText, setClarifyText] = useState("");
  const [footprintTarget, setFootprintTarget] = useState<Record<string, any> | null>(null);
  const [draftHints, setDraftHints] = useState<Array<{ kind: string; ref: string; message: string }>>([]);

  // The tutorial panel hands over a ready-made prompt.
  useEffect(() => {
    if (!tutorialPrefill) return;
    setPrompt(tutorialPrefill);
    setTutorialPrefill(null);
    promptRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    promptRef.current?.focus();
  }, [tutorialPrefill, setTutorialPrefill]);

  // L0 Draft Copilot: checks the draft against approved decisions and the project rule only,
  // never against other people's intents. Debounced; nothing is stored.
  useEffect(() => {
    if (!activeProjectId || prompt.trim().length < 12) {
      setDraftHints([]);
      return;
    }
    const handle = setTimeout(async () => {
      try {
        const res = await apiFetch<{ hints: Array<{ kind: string; ref: string; message: string }> }>(
          `/projects/${activeProjectId}/intents/precheck`,
          { method: "POST", body: JSON.stringify({ draft: prompt }) }
        );
        setDraftHints(res.hints || []);
      } catch {
        setDraftHints([]);
      }
    }, 1000);
    return () => clearTimeout(handle);
  }, [prompt, activeProjectId]);

  const intents = useQuery({
    queryKey: ["intents", activeProjectId, statusFilter, searchQ],
    queryFn: () => {
      const params = new URLSearchParams();
      if (statusFilter) params.set("status", statusFilter);
      if (searchQ) params.set("q", searchQ);
      return apiFetch<Array<Record<string, any>>>(
        `/projects/${activeProjectId}/intents?${params.toString()}`
      );
    },
    enabled: !!activeProjectId,
  });

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!activeProjectId) return;
    setSubmitting(true);
    setFeedback("");
    try {
      const res = await apiFetch<{ intent: Record<string, any>; analysis: Record<string, any> }>(
        `/projects/${activeProjectId}/intents`,
        {
          method: "POST",
          body: JSON.stringify({
            title,
            original_prompt: prompt,
            priority,
            affected_modules: modules
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean),
            acceptance_criteria: criteria
              .split("\n")
              .map((s) => s.trim())
              .filter(Boolean),
          }),
        }
      );
      setPrompt("");
      setTitle("");
      setModules("");
      setCriteria("");
      const fp = res.analysis?.footprint || {};
      const rc = (fp.resource_conflicts || []).length;
      const deps = (fp.dependencies || []).length;
      setFeedback(
        `Submitted (${res.intent.intent_category}) -> Relationship: ${res.analysis?.relationship || "analyzed"}` +
          (rc ? ` · L2 footprint found ${rc} resource overlap${rc > 1 ? "s" : ""}` : "") +
          (deps ? ` · ordered after ${deps} schema change${deps > 1 ? "s" : ""}` : "")
      );
      qc.invalidateQueries({ queryKey: ["intents"] });
      qc.invalidateQueries({ queryKey: ["conflicts"] });
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "Submission failed");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleClarify(e: React.FormEvent) {
    e.preventDefault();
    if (!clarifyTarget) return;
    await apiFetch(`/intents/${clarifyTarget}/clarify`, {
      method: "POST",
      body: JSON.stringify({ clarification: clarifyText }),
    });
    setClarifyTarget(null);
    setClarifyText("");
    qc.invalidateQueries({ queryKey: ["intents"] });
    qc.invalidateQueries({ queryKey: ["conflicts"] });
  }

  async function handleDirectApprove(intentId: string) {
    await apiFetch(`/intents/${intentId}/approve`, { method: "POST" });
    qc.invalidateQueries({ queryKey: ["intents"] });
    qc.invalidateQueries({ queryKey: ["decisions"] });
  }

  return (
    <>
        <div className="space-y-6">
          {/* Prompt Gateway */}
          <div className="cc-card p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h1 className="text-lg font-bold flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-blue-500" />
                  New prompt
                </h1>
                <p className="text-xs text-[var(--text-muted)]">
                  Submit natural-language requirements. CrowdCode converts them into structured Intents and detects conflicts before implementation.
                </p>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {!inTutorial && SAMPLE_PROMPTS.map((sp) => (
                  <button
                    key={sp.label}
                    type="button"
                    onClick={() => {
                      setPrompt(sp.text);
                      setPriority(sp.priority);
                    }}
                    className="px-2.5 py-1 rounded-md border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-xs font-medium"
                  >
                    Fill: {sp.label}
                  </button>
                ))}
              </div>
            </div>

            <form onSubmit={handleSubmit} className="space-y-3">
              <div className="grid md:grid-cols-3 gap-3">
                <input
                  className="cc-input md:col-span-2"
                  placeholder="Optional concise title (auto-generated if blank)"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
                <select
                  className="cc-select"
                  value={priority}
                  onChange={(e) => setPriority(e.target.value)}
                >
                  <option value="critical">Priority: Critical</option>
                  <option value="high">Priority: High</option>
                  <option value="medium">Priority: Medium</option>
                  <option value="low">Priority: Low</option>
                </select>
              </div>
              <textarea
                ref={promptRef}
                className="cc-textarea"
                rows={3}
                required
                placeholder="Describe what you want to change, expected system behavior, and constraints..."
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
              />
              {draftHints.length > 0 && (
                <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-2.5 space-y-1">
                  <div className="text-[11px] font-semibold text-amber-700 dark:text-amber-300 flex items-center gap-1">
                    <AlertTriangle className="w-3 h-3" /> L0 check (decisions and project rule only)
                  </div>
                  {draftHints.map((h, i) => (
                    <div key={i} className="text-xs">
                      {h.message}
                    </div>
                  ))}
                </div>
              )}
              <div className="grid md:grid-cols-2 gap-3">
                <input
                  className="cc-input"
                  placeholder="Affected modules (comma-separated, optional)"
                  value={modules}
                  onChange={(e) => setModules(e.target.value)}
                />
                <input
                  className="cc-input"
                  placeholder="Acceptance criteria (optional)"
                  value={criteria}
                  onChange={(e) => setCriteria(e.target.value)}
                />
              </div>
              <div className="flex items-center justify-between gap-3">
                <div className="text-xs text-[var(--text-muted)]">{feedback}</div>
                <button
                  type="submit"
                  disabled={submitting || !activeProjectId}
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold disabled:opacity-60"
                >
                  <Send className="w-4 h-4" />
                  {submitting ? "Analyzing prompt..." : "Submit & analyze"}
                </button>
              </div>
            </form>
          </div>

          {/* Intent Inbox */}
          <div className="cc-card p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-base font-semibold">All prompts</h2>
              <div className="flex flex-wrap gap-2">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 absolute left-2.5 top-2.5 text-[var(--text-muted)]" />
                  <input
                    className="cc-input pl-8 w-56"
                    placeholder="Search prompts..."
                    value={searchQ}
                    onChange={(e) => setSearchQ(e.target.value)}
                  />
                </div>
                <select
                  className="cc-select w-44"
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                >
                  <option value="">All Statuses</option>
                  <option value="Draft">Draft (Needs Clarification)</option>
                  <option value="Ready">Ready</option>
                  <option value="Conflict Detected">Conflict Detected</option>
                  <option value="Approved">Approved</option>
                  <option value="Completed">Completed</option>
                  <option value="Failed">Failed</option>
                </select>
              </div>
            </div>

            <div className="cc-table-wrap">
              <table className="cc-table">
                <thead>
                  <tr>
                    <th scope="col">Intent & Prompt</th>
                    <th scope="col">Contributor</th>
                    <th scope="col">Category</th>
                    <th scope="col">Modules</th>
                    <th scope="col">Confidence</th>
                    <th scope="col">Status</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(intents.data || []).map((intent) => (
                    <tr key={intent.id}>
                      <td className="max-w-md">
                        <div className="font-medium">{intent.title}</div>
                        <div className="text-xs text-[var(--text-muted)] mt-0.5">{intent.original_prompt}</div>
                        {intent.impact?.missing_information?.length > 0 && (
                          <div className="text-[11px] text-amber-600 dark:text-amber-400 mt-1">
                            Missing: {intent.impact.missing_information.join("; ")}
                          </div>
                        )}
                      </td>
                      <td className="whitespace-nowrap text-xs">
                        {intent.contributor?.full_name || "Unknown"}
                      </td>
                      <td className="whitespace-nowrap text-xs">{intent.intent_category}</td>
                      <td className="text-xs">{(intent.affected_modules || []).join(", ")}</td>
                      <td className="whitespace-nowrap text-xs">
                        {intent.impact ? `${Math.round(intent.impact.confidence_score * 100)}%` : "—"}
                      </td>
                      <td>
                        <StatusBadge value={intent.status} />
                      </td>
                      <td className="whitespace-nowrap">
                        <div className="flex gap-1.5">
                          <button
                            type="button"
                            onClick={() => setFootprintTarget(intent)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-[var(--border-subtle)] text-xs hover:bg-[var(--bg-muted)]"
                            title="Impact footprint (L2)"
                          >
                            <Footprints className="w-3 h-3" />
                            Footprint
                          </button>
                          {intent.status === "Draft" && (
                            <button
                              type="button"
                              onClick={() => setClarifyTarget(intent.id)}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded border border-[var(--border-subtle)] text-xs hover:bg-[var(--bg-muted)]"
                            >
                              <HelpCircle className="w-3 h-3" />
                              Clarify
                            </button>
                          )}
                          {intent.status === "Ready" && (
                            <button
                              type="button"
                              onClick={() => handleDirectApprove(intent.id)}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded bg-emerald-600 text-white text-xs"
                            >
                              <CheckCircle2 className="w-3 h-3" />
                              Approve
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <ModalDialog
            open={!!footprintTarget}
            onClose={() => setFootprintTarget(null)}
            title={`Impact footprint: ${footprintTarget?.title || ""}`}
          >
            {footprintTarget && <FootprintPanel intentId={footprintTarget.id} />}
          </ModalDialog>

          <ModalDialog
            open={!!clarifyTarget}
            onClose={() => setClarifyTarget(null)}
            title="Clarify Intent Requirements"
          >
            <form onSubmit={handleClarify} className="space-y-3">
              <textarea
                className="cc-textarea"
                rows={4}
                required
                placeholder="Provide specific module, SLA, and acceptance criteria..."
                value={clarifyText}
                onChange={(e) => setClarifyText(e.target.value)}
              />
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setClarifyTarget(null)}
                  className="px-3 py-1.5 rounded border border-[var(--border-subtle)] text-sm"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 rounded bg-blue-600 text-white text-sm font-semibold"
                >
                  Save & Re-Analyze
                </button>
              </div>
            </form>
          </ModalDialog>
        </div>
    </>
  );
}
