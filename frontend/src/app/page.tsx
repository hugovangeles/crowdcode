"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Bot, CheckCircle2, CircleAlert, Cpu, FileCheck2, Inbox, Plus } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell, ProjectSummary } from "@/components/AppShell";
import { ModalDialog } from "@/components/ModalDialog";
import { describeRepo, RepoConnectForm } from "@/components/RepoConnectForm";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function OverviewPage() {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const wsEvents = useAppStore((s) => s.wsEvents);
  const [wizardOpen, setWizardOpen] = useState(false);

  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("new") === "1") {
      setWizardOpen(true);
      window.history.replaceState(null, "", "/");
    }
  }, []);

  const repo = useQuery({
    queryKey: ["repo", activeProjectId, ""],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}/repository`),
    enabled: !!activeProjectId,
  });
  const repoInfo = describeRepo(repo.data?.repository);

  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: () => apiFetch<ProjectSummary[]>("/projects"),
  });

  const intents = useQuery({
    queryKey: ["intents", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/intents`),
    enabled: !!activeProjectId,
  });

  const conflicts = useQuery({
    queryKey: ["conflicts", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/conflicts`),
    enabled: !!activeProjectId,
  });

  const decisions = useQuery({
    queryKey: ["decisions", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/decisions`),
    enabled: !!activeProjectId,
  });

  const tasks = useQuery({
    queryKey: ["tasks", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/execution-queue`),
    enabled: !!activeProjectId,
  });

  const agents = useQuery({
    queryKey: ["agent-capabilities"],
    queryFn: () => apiFetch<Array<Record<string, any>>>("/agents/capabilities"),
  });

  const unresolvedConflicts = (conflicts.data || []).filter((c) => c.status !== "Resolved");
  const pendingIntents = (intents.data || []).filter((i) => !["Completed", "Rejected"].includes(i.status));
  const activeTasks = (tasks.data || []).filter((t) => !["Completed", "Cancelled"].includes(t.status));

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h1 className="text-xl font-bold tracking-tight">Overview</h1>
              <p className="text-sm text-[var(--text-muted)]">
                Your projects, what needs attention, and where the Central Coding Agent writes code.
              </p>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setWizardOpen(true)}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-sm font-semibold"
              >
                <Plus className="w-4 h-4" />
                New project
              </button>
              <Link
                href="/prompts"
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold transition"
              >
                New prompt
                <ArrowRight className="w-4 h-4" />
              </Link>
            </div>
          </div>

          <div className="cc-card p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-2 min-w-0">
              {repoInfo.ok ? (
                <CheckCircle2 className="w-4 h-4 mt-0.5 text-emerald-500 shrink-0" />
              ) : (
                <CircleAlert className="w-4 h-4 mt-0.5 text-amber-500 shrink-0" />
              )}
              <div className="min-w-0">
                <div className="text-xs text-[var(--text-muted)]">Repository for the active project</div>
                <div className="text-sm font-semibold truncate">{repo.data ? repoInfo.label : "Loading…"}</div>
                <div className="text-xs text-[var(--text-muted)]">{repoInfo.detail}</div>
              </div>
            </div>
            <Link
              href="/repository"
              className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs font-semibold hover:bg-[var(--bg-muted)]"
            >
              {repoInfo.ok ? "View code" : "Connect a repository"}
            </Link>
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="cc-card p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)] mb-1">
                <span>Open prompts</span>
                <Inbox className="w-4 h-4 text-blue-500" />
              </div>
              <div className="text-2xl font-bold">{pendingIntents.length}</div>
              <div className="text-xs text-[var(--text-muted)] mt-1">{(intents.data || []).length} total submitted</div>
            </div>

            <div className="cc-card p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)] mb-1">
                <span>Open conflicts</span>
                <AlertTriangle className="w-4 h-4 text-rose-500" />
              </div>
              <div className="text-2xl font-bold">{unresolvedConflicts.length}</div>
              <div className="text-xs text-[var(--text-muted)] mt-1">{(conflicts.data || []).length} total detected</div>
            </div>

            <div className="cc-card p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)] mb-1">
                <span>Decisions</span>
                <FileCheck2 className="w-4 h-4 text-emerald-500" />
              </div>
              <div className="text-2xl font-bold">{(decisions.data || []).length}</div>
              <div className="text-xs text-[var(--text-muted)] mt-1">Traceable to Project State</div>
            </div>

            <div className="cc-card p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)] mb-1">
                <span>Active coding tasks</span>
                <Cpu className="w-4 h-4 text-amber-500" />
              </div>
              <div className="text-2xl font-bold">{activeTasks.length}</div>
              <div className="text-xs text-[var(--text-muted)] mt-1">{(tasks.data || []).length} total queued</div>
            </div>
          </div>

          <div className="grid lg:grid-cols-3 gap-5">
            <div className="cc-card p-4 lg:col-span-2 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">Recent prompts</h2>
                <Link href="/prompts" className="text-xs text-blue-600 dark:text-blue-400 hover:underline">
                  All prompts
                </Link>
              </div>
              {(intents.data || []).length === 0 ? (
                <div className="py-8 text-center text-sm text-[var(--text-muted)]">
                  No prompts yet. Open Prompts to submit one.
                </div>
              ) : (
                <div className="space-y-2">
                  {(intents.data || []).slice(0, 5).map((intent) => (
                    <div
                      key={intent.id}
                      className="p-3 rounded-lg border border-[var(--border-subtle)] flex items-start justify-between gap-3"
                    >
                      <div className="min-w-0">
                        <div className="text-sm font-medium truncate">{intent.title}</div>
                        <div className="text-xs text-[var(--text-muted)] mt-0.5 line-clamp-1">
                          {intent.contributor?.full_name}: &ldquo;{intent.original_prompt}&rdquo;
                        </div>
                      </div>
                      <StatusBadge value={intent.status} />
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="space-y-5">
              <div className="cc-card p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold flex items-center gap-1.5">
                    <Bot className="w-4 h-4 text-blue-500" />
                    Coding Agent Health
                  </h2>
                  <Link href="/agent-settings" className="text-xs text-blue-600 dark:text-blue-400 hover:underline">
                    Configure
                  </Link>
                </div>
                <div className="space-y-2">
                  {(agents.data || []).map((ag) => (
                    <div key={ag.id} className="flex items-center justify-between text-xs py-1 border-b border-[var(--border-subtle)] last:border-0">
                      <span className="font-medium truncate pr-2">{ag.display_name}</span>
                      <StatusBadge value={ag.status} />
                    </div>
                  ))}
                </div>
              </div>

              <div className="cc-card p-4 space-y-2">
                <h2 className="text-sm font-semibold">Live Real-Time Feed</h2>
                {wsEvents.length === 0 ? (
                  <p className="text-xs text-[var(--text-muted)]">WebSocket connected. Live events appear here.</p>
                ) : (
                  <div className="space-y-1.5 max-h-48 overflow-y-auto">
                    {wsEvents.slice(0, 6).map((ev, idx) => (
                      <div key={idx} className="text-xs p-2 rounded cc-muted">
                        <span className="font-semibold text-blue-600 dark:text-blue-400">{ev.event}</span>
                        <span className="text-[var(--text-muted)] ml-2">
                          {new Date(ev.timestamp).toLocaleTimeString()}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>

          <div className="cc-card p-4">
            <div className="flex items-center justify-between mb-3">
              <h2 className="text-sm font-semibold">Projects</h2>
              <button
                type="button"
                onClick={() => setWizardOpen(true)}
                className="text-xs font-semibold text-blue-600 dark:text-blue-400 hover:underline"
              >
                + New project
              </button>
            </div>
            <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
              {(projects.data || []).map((p) => (
                <div
                  key={p.id}
                  className={`p-3 rounded-lg border border-[var(--border-subtle)] flex flex-col ${
                    activeProjectId === p.id ? "ring-2 ring-blue-500" : ""
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="font-semibold text-sm">{p.name}</div>
                    <StatusBadge value={p.status} />
                  </div>
                  <p className="text-xs text-[var(--text-muted)] mt-1 line-clamp-2 flex-1">
                    {p.description || "No description."}
                  </p>
                  <div className="flex items-center justify-between gap-2 mt-2 text-[11px] text-[var(--text-muted)]">
                    <span className="truncate">Roles: {p.your_roles.join(", ")}</span>
                    <button
                      type="button"
                      onClick={() => setActiveProjectId(p.id)}
                      disabled={activeProjectId === p.id}
                      className={`px-2.5 py-1 rounded-md font-semibold shrink-0 ${
                        activeProjectId === p.id
                          ? "bg-blue-600 text-white"
                          : "border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                      }`}
                    >
                      {activeProjectId === p.id ? "Active" : "Switch"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <NewProjectWizard open={wizardOpen} onClose={() => setWizardOpen(false)} />
        </div>
      </AppShell>
    </AuthGate>
  );
}

function NewProjectWizard({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const [created, setCreated] = useState<ProjectSummary | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [orgId, setOrgId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const orgs = useQuery({
    queryKey: ["organizations"],
    queryFn: () => apiFetch<Array<{ id: string; name: string }>>("/organizations"),
    enabled: open,
  });

  function finish() {
    setCreated(null);
    setName("");
    setDescription("");
    setError("");
    qc.invalidateQueries({ queryKey: ["projects"] });
    qc.invalidateQueries({ queryKey: ["repo"] });
    onClose();
  }

  async function createProject(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    const targetOrg = orgId || orgs.data?.[0]?.id;
    if (!targetOrg) {
      setError("You are not a member of any organization.");
      return;
    }
    setBusy(true);
    try {
      const p = await apiFetch<ProjectSummary>("/projects", {
        method: "POST",
        body: JSON.stringify({ organization_id: targetOrg, name, description }),
      });
      setCreated(p);
      setActiveProjectId(p.id);
      qc.invalidateQueries({ queryKey: ["projects"] });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create project");
    } finally {
      setBusy(false);
    }
  }

  return (
    <ModalDialog
      open={open}
      onClose={created ? finish : onClose}
      title={created ? `Step 2 of 2 · Connect a repository to ${created.name}` : "Step 1 of 2 · New project"}
    >
      {!created ? (
        <form onSubmit={createProject} className="space-y-4">
          <div>
            <label className="block text-xs font-medium mb-1">Organization</label>
            <select className="cc-select" value={orgId || orgs.data?.[0]?.id || ""} onChange={(e) => setOrgId(e.target.value)}>
              {(orgs.data || []).map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Project name</label>
            <input className="cc-input" required value={name} onChange={(e) => setName(e.target.value)} placeholder="Billing Engine v2" />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Description</label>
            <textarea
              className="cc-textarea"
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="What the project is and its scope"
            />
          </div>
          {error && <p className="text-xs text-rose-500">{error}</p>}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] text-sm">
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy}
              className="px-4 py-1.5 rounded-md bg-blue-600 disabled:opacity-60 text-white text-sm font-semibold"
            >
              {busy ? "Creating…" : "Create and continue"}
            </button>
          </div>
        </form>
      ) : (
        <div className="space-y-4">
          <p className="text-xs text-[var(--text-muted)]">
            This is the repository the Central Coding Agent writes code to. Each approved decision is implemented on its
            own branch, checked, and merged into the protected branch only through the merge gate.
          </p>
          <RepoConnectForm projectId={created.id} projectSlug={created.slug} onConnected={finish} submitLabel="Connect and finish" />
          <div className="pt-3 border-t border-[var(--border-subtle)] flex items-center justify-between gap-3">
            <span className="text-[11px] text-[var(--text-muted)]">
              You can connect or change it later under Code.
            </span>
            <button
              type="button"
              onClick={finish}
              className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs font-semibold hover:bg-[var(--bg-muted)]"
            >
              Skip for now
            </button>
          </div>
        </div>
      )}
    </ModalDialog>
  );
}
