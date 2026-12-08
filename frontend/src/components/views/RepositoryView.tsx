"use client";

import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, FileCode2, GitBranch, GitCommit, GitMerge } from "lucide-react";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function RepositoryView({ section }: { section: "prs" | "code" }) {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [selectedFile, setSelectedFile] = useState("");
  const [gateMsg, setGateMsg] = useState("");

  const repoQuery = useQuery({
    queryKey: ["repo", activeProjectId, selectedFile],
    queryFn: () =>
      apiFetch<Record<string, any>>(
        `/projects/${activeProjectId}/repository${selectedFile ? `?file_path=${encodeURIComponent(selectedFile)}` : ""}`
      ),
    enabled: !!activeProjectId && section === "code",
    placeholderData: (prev) => prev,
  });

  useEffect(() => {
    const files: string[] = repoQuery.data?.files || [];
    if (!selectedFile && files.length) {
      setSelectedFile(files.find((f) => /^readme/i.test(f)) || files[0]);
    }
  }, [repoQuery.data, selectedFile]);

  useEffect(() => {
    setSelectedFile("");
  }, [activeProjectId]);

  const prsQuery = useQuery({
    queryKey: ["pull-requests", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/pull-requests`),
    enabled: !!activeProjectId && section === "prs",
  });

  async function approvePr(prId: string) {
    setGateMsg("");
    await apiFetch(`/pull-requests/${prId}/approve`, { method: "POST" });
    qc.invalidateQueries({ queryKey: ["pull-requests"] });
  }

  async function mergePr(prId: string) {
    setGateMsg("");
    try {
      const res = await apiFetch<Record<string, any>>(`/pull-requests/${prId}/merge`, { method: "POST" });
      setGateMsg(
        res.merged
          ? `Merged into protected main branch (${res.commit_sha?.slice(0, 8)}) after re-validating against the latest main. Validated Project State updated.`
          : res.conflict
            ? `Merge stopped: Git conflict in ${(res.conflict_files || []).join(", ") || "unknown files"}. Nothing was overwritten. ${res.resolution || ""}`
            : res.validation_failed
              ? "Merge stopped: after integrating the latest main, validation failed. See the task in the Tasks tab and retry it."
              : `Merge not completed: ${JSON.stringify(res)}`
      );
      qc.invalidateQueries({ queryKey: ["pull-requests"] });
      qc.invalidateQueries({ queryKey: ["repo"] });
      qc.invalidateQueries({ queryKey: ["project-state"] });
      qc.invalidateQueries({ queryKey: ["tasks"] });
      qc.invalidateQueries({ queryKey: ["intents"] });
    } catch (err) {
      setGateMsg(err instanceof Error ? err.message : "Merge gate blocked");
    }
  }

  return (
    <>
        <div className="space-y-6">
          {gateMsg && (
            <div className="p-3 rounded-lg border border-blue-500/30 bg-blue-500/10 text-xs font-medium">
              {gateMsg}
            </div>
          )}

          {/* Pull Requests */}
          {section === "prs" && (
          <div className="cc-card p-5 space-y-4">
            <h2 className="text-base font-semibold">Pull Requests & Merge Gate</h2>
            {(prsQuery.data || []).length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">No pull requests yet. Run a task in the Tasks tab first.</p>
            ) : (
              <div className="space-y-4">
                {(prsQuery.data || []).map((pr) => (
                  <div key={pr.id} className="p-4 rounded-lg border border-[var(--border-subtle)] space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-bold text-sm">PR #{pr.pr_number}</span>
                          <StatusBadge value={pr.status} />
                          <StatusBadge value={pr.merge_gate_status} />
                        </div>
                        <div className="text-sm font-medium mt-1">{pr.title}</div>
                        <div className="text-xs text-[var(--text-muted)]">
                          <code>{pr.source_branch}</code> → <code>{pr.target_branch}</code>
                        </div>
                      </div>
                      {pr.status !== "Merged" && (
                        <div className="flex gap-2">
                          <button
                            type="button"
                            onClick={() => approvePr(pr.id)}
                            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs font-semibold hover:bg-[var(--bg-muted)]"
                          >
                            <Check className="w-3.5 h-3.5" />
                            Approve PR
                          </button>
                          <button
                            type="button"
                            onClick={() => mergePr(pr.id)}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold"
                          >
                            <GitMerge className="w-3.5 h-3.5" />
                            Execute Merge Gate
                          </button>
                        </div>
                      )}
                    </div>

                    <div className="text-xs p-2.5 rounded cc-muted">
                      <strong>{pr.ai_review_summary}</strong>
                      <span className="ml-3 text-[var(--text-muted)]">
                        Human Approvers: {(pr.human_approved_by || []).join(", ") || "None yet"}
                      </span>
                    </div>

                    {pr.validation && (
                      <div className="flex flex-wrap gap-2">
                        {pr.validation.results.map((r: Record<string, any>, idx: number) => (
                          <div key={idx} className="text-xs flex items-center gap-1.5 px-2 py-1 rounded border border-[var(--border-subtle)]">
                            <span>{r.check_name}</span>
                            <StatusBadge value={r.status} />
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
          )}

          {/* Repository Browser */}
          {section === "code" && repoQuery.data && (
            <div className="grid lg:grid-cols-3 gap-5">
              <div className="cc-card p-4 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold flex items-center gap-1.5">
                    <GitBranch className="w-3.5 h-3.5" />
                    {repoQuery.data.repository.repo_name}
                  </span>
                  <span className="text-[var(--text-muted)]">{repoQuery.data.branches.length} branches</span>
                </div>
                <div className="space-y-1">
                  {(repoQuery.data.files || []).map((f: string) => (
                    <button
                      key={f}
                      type="button"
                      onClick={() => setSelectedFile(f)}
                      className={`w-full text-left px-2.5 py-1.5 rounded text-xs font-mono flex items-center gap-1.5 ${
                        selectedFile === f
                          ? "bg-blue-600 text-white"
                          : "hover:bg-[var(--bg-muted)]"
                      }`}
                    >
                      <FileCode2 className="w-3.5 h-3.5 shrink-0" />
                      <span className="truncate">{f}</span>
                    </button>
                  ))}
                </div>
                <div className="pt-3 border-t border-[var(--border-subtle)] space-y-1.5">
                  <div className="text-xs font-semibold">Recent Commits</div>
                  {(repoQuery.data.commits || []).slice(0, 6).map((c: Record<string, any>) => (
                    <div key={c.sha} className="text-[11px]">
                      <div className="font-mono text-blue-600 dark:text-blue-400 flex items-center gap-1">
                        <GitCommit className="w-3 h-3" />
                        {c.sha.slice(0, 8)}
                      </div>
                      <div className="text-[var(--text-muted)] truncate">{c.message}</div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="cc-card p-4 lg:col-span-2">
                <div className="text-xs font-mono font-semibold pb-2 mb-2 border-b border-[var(--border-subtle)]">
                  {repoQuery.data.selected_file?.path || selectedFile}
                </div>
                <pre className="text-xs p-3 rounded-lg cc-muted overflow-x-auto max-h-[30rem]">
                  {repoQuery.data.selected_file?.content || "Select a file from the repository tree."}
                </pre>
              </div>
            </div>
          )}
        </div>
    </>
  );
}
