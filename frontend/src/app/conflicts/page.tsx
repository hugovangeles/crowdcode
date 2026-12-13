"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Flame, MessageSquare } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function ConflictsPage() {
  const activeProjectId = useAppStore((s) => s.activeProjectId);

  const conflicts = useQuery({
    queryKey: ["conflicts", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/conflicts`),
    enabled: !!activeProjectId,
  });
  const rooms = useQuery({
    queryKey: ["discussions", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/discussions`),
    enabled: !!activeProjectId,
  });
  const hot = useQuery({
    queryKey: ["hot-files", activeProjectId],
    queryFn: () => apiFetch<{ files: Array<Record<string, any>> }>(`/projects/${activeProjectId}/hot-files`),
    enabled: !!activeProjectId,
  });
  const messageCount = (roomId: string | null) =>
    (rooms.data || []).find((r) => r.id === roomId)?.messages?.length ?? 0;

  const list = conflicts.data || [];
  // Decided, dismissed and deferred conflicts are all closed: only the rest still needs people.
  const CLOSED = new Set(["Resolved", "Dismissed", "Deferred"]);
  const open = list.filter((c) => !CLOSED.has(c.status));
  const resolved = list.filter((c) => CLOSED.has(c.status));

  function Row({ c }: { c: Record<string, any> }) {
    const prop = c.proposals?.[0];
    const rec = prop?.options?.find((o: Record<string, any>) => o.is_recommended);
    return (
      <Link
        href={`/conflicts/${c.id}`}
        className="cc-card p-4 flex items-center gap-4 hover:ring-1 hover:ring-blue-500/50 transition"
      >
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-bold px-2 py-0.5 rounded bg-rose-500/10 text-rose-600 dark:text-rose-400">
              {c.conflict_code}
            </span>
            <StatusBadge value={c.severity} />
            <StatusBadge value={c.status} />
            {c.detected_stage && (
              <span
                className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-blue-500/10 text-blue-600 dark:text-blue-400"
                title={`Caught at ${c.detected_stage}${c.detected_by ? ` by ${c.detected_by}` : ""}`}
              >
                Caught at {c.detected_stage}
              </span>
            )}
          </div>
          <div className="font-semibold text-sm truncate">{c.topic}</div>
          <div className="text-xs text-[var(--text-muted)] line-clamp-1">
            {c.analysis?.summary || c.conflict_category}
          </div>
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-[var(--text-muted)]">
            <span>{c.sides.length} conflicting prompts</span>
            {prop && <span>Options {prop.options.map((o: Record<string, any>) => o.option_key).join(" / ")}</span>}
            {rec && <span className="text-emerald-600 dark:text-emerald-400">AI suggests {rec.option_key}</span>}
            {c.room_id && (
              <span className="inline-flex items-center gap-1">
                <MessageSquare className="w-3 h-3" />
                {messageCount(c.room_id)} messages
              </span>
            )}
          </div>
        </div>
        <ChevronRight className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
      </Link>
    );
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-6">
          {(hot.data?.files || []).length > 0 && (
            <section className="cc-card p-4 space-y-2">
              <div className="flex items-center gap-2">
                <Flame className="w-4 h-4 text-orange-500" />
                <h2 className="text-sm font-semibold">Hot shared files</h2>
              </div>
              <ul className="space-y-1.5">
                {(hot.data?.files || []).slice(0, 8).map((h) => (
                  <li key={h.path} className="text-xs">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono font-semibold">{h.path}</span>
                      <span className="text-[var(--text-muted)]">
                        {h.touches} changes ({h.merged} merged, {h.planned} planned, {h.live} in progress)
                      </span>
                    </div>
                    <div className="text-[var(--text-muted)]">{h.suggestion}</div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {list.length === 0 ? (
            <div className="cc-card p-8 text-center text-sm text-[var(--text-muted)]">
              No conflicts.
            </div>
          ) : (
            <>
              <section className="space-y-2">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                  Open ({open.length})
                </h2>
                {open.length === 0 ? (
                  <p className="text-xs text-[var(--text-muted)]">Nothing open.</p>
                ) : (
                  open.map((c) => <Row key={c.id} c={c} />)
                )}
              </section>
              {resolved.length > 0 && (
                <details className="group space-y-2">
                  <summary className="cursor-pointer list-none [&::-webkit-details-marker]:hidden text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)] hover:text-[var(--text-primary)]">
                    <span className="inline-block transition group-open:rotate-90">›</span> Closed ({resolved.length})
                  </summary>
                  <div className="space-y-2 pt-2">
                    {resolved.map((c) => (
                      <Row key={c.id} c={c} />
                    ))}
                  </div>
                </details>
              )}
            </>
          )}
        </div>
      </AppShell>
    </AuthGate>
  );
}
