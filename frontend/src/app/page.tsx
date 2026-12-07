"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Bot, Cpu, FileCheck2, Inbox } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell, ProjectSummary } from "@/components/AppShell";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function DashboardPage() {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const wsEvents = useAppStore((s) => s.wsEvents);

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
              <h1 className="text-xl font-bold tracking-tight">Organization & Project Command Center</h1>
              <p className="text-sm text-[var(--text-muted)]">
                Intent-first coordination across humans, AI conflict mediation, and centralized execution.
              </p>
            </div>
            <Link
              href="/intents"
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold transition"
            >
              Submit New Intent
              <ArrowRight className="w-4 h-4" />
            </Link>
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="cc-card p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)] mb-1">
                <span>Pending Intents</span>
                <Inbox className="w-4 h-4 text-blue-500" />
              </div>
              <div className="text-2xl font-bold">{pendingIntents.length}</div>
              <div className="text-xs text-[var(--text-muted)] mt-1">{(intents.data || []).length} total submitted</div>
            </div>

            <div className="cc-card p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)] mb-1">
                <span>Unresolved Conflicts</span>
                <AlertTriangle className="w-4 h-4 text-rose-500" />
              </div>
              <div className="text-2xl font-bold">{unresolvedConflicts.length}</div>
              <div className="text-xs text-[var(--text-muted)] mt-1">{(conflicts.data || []).length} total detected</div>
            </div>

            <div className="cc-card p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)] mb-1">
                <span>Immutable Decisions</span>
                <FileCheck2 className="w-4 h-4 text-emerald-500" />
              </div>
              <div className="text-2xl font-bold">{(decisions.data || []).length}</div>
              <div className="text-xs text-[var(--text-muted)] mt-1">Traceable to Project State</div>
            </div>

            <div className="cc-card p-4">
              <div className="flex items-center justify-between text-xs text-[var(--text-muted)] mb-1">
                <span>Active Coding Tasks</span>
                <Cpu className="w-4 h-4 text-amber-500" />
              </div>
              <div className="text-2xl font-bold">{activeTasks.length}</div>
              <div className="text-xs text-[var(--text-muted)] mt-1">{(tasks.data || []).length} total queued</div>
            </div>
          </div>

          <div className="grid lg:grid-cols-3 gap-5">
            <div className="cc-card p-4 lg:col-span-2 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">Recent Intents & Status</h2>
                <Link href="/intents" className="text-xs text-blue-600 dark:text-blue-400 hover:underline">
                  View Intent Inbox
                </Link>
              </div>
              {(intents.data || []).length === 0 ? (
                <div className="py-8 text-center text-sm text-[var(--text-muted)]">
                  No intents submitted yet. Open Intent Inbox to submit Ben, Jimmy, and Bear&apos;s prompts.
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
            <h2 className="text-sm font-semibold mb-3">Managed Projects</h2>
            <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
              {(projects.data || []).map((p) => (
                <div key={p.id} className="p-3 rounded-lg border border-[var(--border-subtle)]">
                  <div className="flex items-center justify-between gap-2">
                    <div className="font-semibold text-sm">{p.name}</div>
                    <StatusBadge value={p.status} />
                  </div>
                  <p className="text-xs text-[var(--text-muted)] mt-1 line-clamp-2">{p.description}</p>
                  <div className="text-[11px] text-[var(--text-muted)] mt-2">
                    Branch: <code>{p.canonical_branch}</code> • Roles: {p.your_roles.join(", ")}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </AppShell>
    </AuthGate>
  );
}
