"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, FolderGit2 } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell, ProjectSummary } from "@/components/AppShell";
import { describeRepo, RepoConnectForm } from "@/components/RepoConnectForm";
import RepositoryView from "@/components/views/RepositoryView";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function RepositoryPage() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [editing, setEditing] = useState(false);

  const projects = useQuery({ queryKey: ["projects"], queryFn: () => apiFetch<ProjectSummary[]>("/projects") });
  const project = (projects.data || []).find((p) => p.id === activeProjectId);
  const repoQuery = useQuery({
    queryKey: ["repo", activeProjectId, ""],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}/repository`),
    enabled: !!activeProjectId,
  });
  const info = describeRepo(repoQuery.data?.repository);

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div>
            <h1 className="text-xl font-bold flex items-center gap-2">
              <FolderGit2 className="w-5 h-5 text-blue-500" />
              Code
            </h1>
            <p className="text-sm text-[var(--text-muted)]">
              The repository the Central Coding Agent writes to, its files and its commit history.
            </p>
          </div>

          <div className="cc-card p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-start gap-2 min-w-0">
                {info.ok ? (
                  <CheckCircle2 className="w-4 h-4 mt-0.5 text-emerald-500 shrink-0" />
                ) : (
                  <CircleAlert className="w-4 h-4 mt-0.5 text-amber-500 shrink-0" />
                )}
                <div className="min-w-0">
                  <div className="text-sm font-semibold truncate">{info.label}</div>
                  <div className="text-xs text-[var(--text-muted)]">
                    {info.detail}
                    {repoQuery.data?.repository?.default_branch && (
                      <>
                        {" "}
                        · protected branch <code>{repoQuery.data.repository.default_branch}</code>
                      </>
                    )}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setEditing((v) => !v)}
                className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs font-semibold hover:bg-[var(--bg-muted)]"
              >
                {editing ? "Cancel" : "Change repository"}
              </button>
            </div>
            {editing && activeProjectId && (
              <div className="pt-3 border-t border-[var(--border-subtle)]">
                <RepoConnectForm
                  projectId={activeProjectId}
                  projectSlug={project?.slug}
                  onConnected={() => {
                    setEditing(false);
                    qc.invalidateQueries({ queryKey: ["repo"] });
                  }}
                />
              </div>
            )}
          </div>

          <RepositoryView section="code" />
        </div>
      </AppShell>
    </AuthGate>
  );
}
