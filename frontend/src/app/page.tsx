"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  ArrowUpRight,
  Bot,
  CheckCircle2,
  CircleAlert,
  Cpu,
  FileCheck2,
  GitBranch,
  Inbox,
  Plus,
  Radio,
} from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell, openNewProjectDialog, ProjectAvatar, ProjectSummary } from "@/components/AppShell";
import { ProjectRuleCard } from "@/components/ProjectRuleCard";
import { describeRepo } from "@/components/RepoConnectForm";
import { StatusBadge } from "@/components/StatusBadge";
import { TutorialStartCard } from "@/components/TutorialPanel";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

type Row = Record<string, any>;

export default function OverviewPage() {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const wsEvents = useAppStore((s) => s.wsEvents);
  const qc = useQueryClient();
  const [approveError, setApproveError] = useState("");
  async function approveIntent(intentId: string) {
    setApproveError("");
    try {
      await apiFetch(`/intents/${intentId}/approve`, { method: "POST" });
    } catch (e) {
      setApproveError(e instanceof Error ? e.message : "Could not approve");
    }
    qc.invalidateQueries({ queryKey: ["intents"] });
    qc.invalidateQueries({ queryKey: ["decisions"] });
  }

  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: () => apiFetch<ProjectSummary[]>("/projects"),
  });
  const project = (projects.data || []).find((p) => p.id === activeProjectId);

  const repo = useQuery({
    queryKey: ["repo", activeProjectId, ""],
    queryFn: () => apiFetch<Row>(`/projects/${activeProjectId}/repository`),
    enabled: !!activeProjectId,
  });
  const repoInfo = describeRepo(repo.data?.repository);

  const intents = useQuery({
    queryKey: ["intents", activeProjectId],
    queryFn: () => apiFetch<Row[]>(`/projects/${activeProjectId}/intents`),
    enabled: !!activeProjectId,
  });
  const conflicts = useQuery({
    queryKey: ["conflicts", activeProjectId],
    queryFn: () => apiFetch<Row[]>(`/projects/${activeProjectId}/conflicts`),
    enabled: !!activeProjectId,
  });
  const decisions = useQuery({
    queryKey: ["decisions", activeProjectId],
    queryFn: () => apiFetch<Row[]>(`/projects/${activeProjectId}/decisions`),
    enabled: !!activeProjectId,
  });
  const tasks = useQuery({
    queryKey: ["tasks", activeProjectId],
    queryFn: () => apiFetch<Row[]>(`/projects/${activeProjectId}/execution-queue`),
    enabled: !!activeProjectId,
  });
  const agents = useQuery({
    queryKey: ["agent-capabilities"],
    queryFn: () => apiFetch<Row[]>("/agents/capabilities"),
  });

  const unresolvedConflicts = (conflicts.data || []).filter((c) => c.status !== "Resolved");
  const pendingIntents = (intents.data || []).filter((i) => !["Completed", "Rejected"].includes(i.status));
  const activeTasks = (tasks.data || []).filter((t) => !["Completed", "Cancelled"].includes(t.status));

  const noProjects = projects.isSuccess && (projects.data || []).length === 0;

  return (
    <AuthGate>
      <AppShell description="What needs your attention in this project right now.">
        {noProjects ? (
          <EmptyProjects />
        ) : (
          <div className="space-y-6">
            <TutorialStartCard />
            {/* Project hero */}
            <section className="cc-card overflow-hidden">
              <div className="p-5 md:p-6 flex flex-wrap items-start justify-between gap-4 bg-gradient-to-br from-blue-500/10 via-transparent to-violet-500/10">
                <div className="flex items-start gap-4 min-w-0">
                  {project ? (
                    <ProjectAvatar project={project} size="lg" />
                  ) : (
                    <span className="w-10 h-10 rounded-xl bg-[var(--bg-muted)] shrink-0" />
                  )}
                  <div className="min-w-0">
                    <h2 className="text-xl font-bold tracking-tight truncate">{project?.name || "Overview"}</h2>
                    <p className="text-sm text-[var(--text-muted)] mt-0.5 line-clamp-2 max-w-2xl">
                      {project?.description || "What needs attention, and where the Central Coding Agent writes code."}
                    </p>
                    {project && (
                      <div className="flex flex-wrap items-center gap-2 mt-2.5">
                        <StatusBadge value={project.status} />
                        {project.your_roles.map((r) => (
                          <span
                            key={r}
                            className="px-2 py-0.5 rounded-full text-[11px] font-medium border border-[var(--border-subtle)] text-[var(--text-muted)]"
                          >
                            {r}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
                <Link
                  href="/prompts"
                  className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold shadow-sm transition"
                >
                  New prompt
                  <ArrowRight className="w-4 h-4" />
                </Link>
              </div>

              <div className="px-5 md:px-6 py-3 border-t border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <GitBranch className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
                  <span className="text-sm font-medium truncate">{repo.data ? repoInfo.label : "Loading repository…"}</span>
                  {repo.data && (
                    <span
                      className={`inline-flex items-center gap-1 text-[11px] font-medium shrink-0 ${
                        repoInfo.ok ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600 dark:text-amber-400"
                      }`}
                    >
                      {repoInfo.ok ? <CheckCircle2 className="w-3.5 h-3.5" /> : <CircleAlert className="w-3.5 h-3.5" />}
                      <span className="hidden sm:inline">{repoInfo.detail}</span>
                    </span>
                  )}
                </div>
                <Link
                  href="/repository"
                  className="inline-flex items-center gap-1 text-xs font-semibold text-blue-600 dark:text-blue-400 hover:underline shrink-0"
                >
                  {repoInfo.ok ? "View code" : "Connect a repository"}
                  <ArrowUpRight className="w-3.5 h-3.5" />
                </Link>
              </div>
            </section>

            {/* Stats */}
            <section className="grid grid-cols-2 lg:grid-cols-4 gap-4">
              <StatCard
                href="/prompts"
                label="Open prompts"
                value={pendingIntents.length}
                sub={`${(intents.data || []).length} submitted`}
                icon={Inbox}
                tone="blue"
              />
              <StatCard
                href="/conflicts"
                label="Open conflicts"
                value={unresolvedConflicts.length}
                sub={`${(conflicts.data || []).length} detected`}
                icon={AlertTriangle}
                tone={unresolvedConflicts.length ? "rose" : "slate"}
              />
              <StatCard
                href="/history?tab=decisions"
                label="Decisions"
                value={(decisions.data || []).length}
                sub="Traceable to project state"
                icon={FileCheck2}
                tone="emerald"
              />
              <StatCard
                href="/execution"
                label="Active coding tasks"
                value={activeTasks.length}
                sub={`${(tasks.data || []).length} queued in total`}
                icon={Cpu}
                tone="amber"
              />
            </section>

            {activeProjectId && <ProjectRuleCard projectId={activeProjectId} />}

            {/* Activity */}
            <section className="grid lg:grid-cols-3 gap-5">
              <div className="cc-card lg:col-span-2 flex flex-col">
                <PanelHeader title="Requests" icon={Inbox} href="/prompts" linkLabel="Agent sessions" />
                {approveError && <div className="mx-4 mb-2 text-xs text-rose-600">{approveError}</div>}
                {(intents.data || []).length === 0 ? (
                  <div className="flex-1 py-12 flex flex-col items-center justify-center text-center gap-2">
                    <Inbox className="w-8 h-8 text-[var(--text-muted)] opacity-50" />
                    <p className="text-sm text-[var(--text-muted)]">No prompts yet.</p>
                    <Link href="/prompts" className="text-xs font-semibold text-blue-600 dark:text-blue-400 hover:underline">
                      Submit the first one
                    </Link>
                  </div>
                ) : (
                  <ul className="divide-y divide-[var(--border-subtle)]">
                    {[...(intents.data || [])]
                      .sort((a, b) => Number(b.status === "Ready") - Number(a.status === "Ready")) // waiting for approval first
                      .slice(0, 8)
                      .map((intent) => (
                      <li key={intent.id} className="flex items-center">
                        <Link
                          href="/prompts"
                          className="flex-1 min-w-0 px-4 py-3 flex items-start gap-3 hover:bg-[var(--bg-muted)] transition"
                        >
                          <span
                            className="w-7 h-7 rounded-full shrink-0 inline-flex items-center justify-center text-[11px] font-bold text-white"
                            style={{ backgroundColor: intent.contributor?.avatar_color || "#64748b" }}
                          >
                            {(intent.contributor?.full_name || "?").charAt(0).toUpperCase()}
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="text-sm font-medium truncate">{intent.title}</div>
                            <div className="text-xs text-[var(--text-muted)] mt-0.5 line-clamp-1">
                              <span className="font-medium">{intent.contributor?.full_name}</span> · &ldquo;
                              {intent.original_prompt}&rdquo;
                            </div>
                          </div>
                          <StatusBadge value={intent.status} />
                        </Link>
                        {intent.status === "Ready" && (
                          <button
                            type="button"
                            onClick={() => approveIntent(intent.id)}
                            className="mr-4 shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold"
                          >
                            Approve
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="space-y-5">
                <div className="cc-card">
                  <PanelHeader title="Coding agent health" icon={Bot} href="/agent-settings" linkLabel="Configure" />
                  <ul className="px-4 pb-3 pt-1">
                    {(agents.data || []).length === 0 && (
                      <li className="py-3 text-xs text-[var(--text-muted)]">No agents registered.</li>
                    )}
                    {(agents.data || []).map((ag) => (
                      <li
                        key={ag.id}
                        className="flex items-center justify-between gap-2 text-xs py-2 border-b border-[var(--border-subtle)] last:border-0"
                      >
                        <span className="flex items-center gap-2 min-w-0">
                          <span className={`w-2 h-2 rounded-full shrink-0 ${agentDot(ag.status)}`} />
                          <span className="font-medium truncate">{ag.display_name}</span>
                        </span>
                        <StatusBadge value={ag.status} />
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="cc-card">
                  <div className="px-4 pt-4 pb-2 flex items-center justify-between">
                    <h2 className="text-sm font-semibold flex items-center gap-1.5">
                      <Activity className="w-4 h-4 text-violet-500" />
                      Live feed
                    </h2>
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
                      <span className="relative flex w-2 h-2">
                        <span className="absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75 animate-ping" />
                        <span className="relative inline-flex w-2 h-2 rounded-full bg-emerald-500" />
                      </span>
                      Live
                    </span>
                  </div>
                  <div className="px-4 pb-4">
                    {wsEvents.length === 0 ? (
                      <div className="py-6 flex flex-col items-center gap-1.5 text-center">
                        <Radio className="w-6 h-6 text-[var(--text-muted)] opacity-50" />
                        <p className="text-xs text-[var(--text-muted)]">Listening. Project events show up here as they happen.</p>
                      </div>
                    ) : (
                      <ol className="relative border-l border-[var(--border-subtle)] ml-1 space-y-2.5 max-h-56 overflow-y-auto">
                        {wsEvents.slice(0, 8).map((ev, idx) => (
                          <li key={idx} className="pl-3 relative">
                            <span className="absolute -left-[4.5px] top-1.5 w-2 h-2 rounded-full bg-violet-500" />
                            <div className="text-xs font-semibold">{ev.event.replace(/[._]/g, " ")}</div>
                            <div className="text-[11px] text-[var(--text-muted)]">
                              {new Date(ev.timestamp).toLocaleTimeString()}
                            </div>
                          </li>
                        ))}
                      </ol>
                    )}
                  </div>
                </div>
              </div>
            </section>
          </div>
        )}
      </AppShell>
    </AuthGate>
  );
}

const TONES = {
  blue: "bg-blue-500/10 text-blue-600 dark:text-blue-400",
  rose: "bg-rose-500/10 text-rose-600 dark:text-rose-400",
  emerald: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
  amber: "bg-amber-500/10 text-amber-600 dark:text-amber-400",
  slate: "bg-slate-500/10 text-slate-500 dark:text-slate-400",
} as const;

function StatCard({
  href,
  label,
  value,
  sub,
  icon: Icon,
  tone,
}: {
  href: string;
  label: string;
  value: number;
  sub: string;
  icon: typeof Inbox;
  tone: keyof typeof TONES;
}) {
  return (
    <Link
      href={href}
      className="group cc-card p-4 flex flex-col gap-3 hover:border-blue-500/50 hover:shadow-md transition"
    >
      <div className="flex items-center justify-between">
        <span className={`w-9 h-9 rounded-lg inline-flex items-center justify-center ${TONES[tone]}`}>
          <Icon className="w-4.5 h-4.5" />
        </span>
        <ArrowUpRight className="w-4 h-4 text-[var(--text-muted)] opacity-0 group-hover:opacity-100 transition" />
      </div>
      <div>
        <div className="text-3xl font-bold tracking-tight tabular-nums">{value}</div>
        <div className="text-sm font-medium mt-0.5">{label}</div>
        <div className="text-xs text-[var(--text-muted)] mt-0.5">{sub}</div>
      </div>
    </Link>
  );
}

function PanelHeader({
  title,
  icon: Icon,
  href,
  linkLabel,
}: {
  title: string;
  icon: typeof Inbox;
  href: string;
  linkLabel: string;
}) {
  return (
    <div className="px-4 pt-4 pb-2 flex items-center justify-between">
      <h2 className="text-sm font-semibold flex items-center gap-1.5">
        <Icon className="w-4 h-4 text-blue-500" />
        {title}
      </h2>
      <Link href={href} className="text-xs font-medium text-blue-600 dark:text-blue-400 hover:underline">
        {linkLabel}
      </Link>
    </div>
  );
}

function agentDot(status: string | undefined) {
  const s = (status || "").toLowerCase();
  if (["down", "offline", "error", "unavailable", "disabled"].some((k) => s.includes(k))) return "bg-rose-500";
  if (["healthy", "online", "available", "active", "ready"].some((k) => s.includes(k))) return "bg-emerald-500";
  if (["degraded", "busy", "warn"].some((k) => s.includes(k))) return "bg-amber-500";
  return "bg-slate-400";
}

function EmptyProjects() {
  return (
    <div className="space-y-6">
      <TutorialStartCard />
      <div className="cc-card p-10 md:p-16 flex flex-col items-center text-center gap-3">
        <span className="w-12 h-12 rounded-2xl bg-blue-500/10 text-blue-600 dark:text-blue-400 inline-flex items-center justify-center">
          <GitBranch className="w-6 h-6" />
        </span>
        <h1 className="text-lg font-bold">Create your first project</h1>
        <p className="text-sm text-[var(--text-muted)] max-w-md">
          A project ties your team&rsquo;s prompts, decisions and the repository the Central Coding Agent writes to.
        </p>
        <button
          type="button"
          onClick={openNewProjectDialog}
          className="mt-2 inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold"
        >
          <Plus className="w-4 h-4" />
          New project
        </button>
      </div>
    </div>
  );
}
