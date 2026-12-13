"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeftRight } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

type Hotspot = {
  chain_id: string;
  topic: string;
  flips: number;
  people: string[];
  last_at: string | null;
  state: "watching" | "in_conflicts" | "decided";
  conflict_id: string | null;
  conflict_code: string | null;
};

const STATE_LABEL: Record<Hotspot["state"], string> = {
  watching: "Undone once, watching",
  in_conflicts: "Team is deciding",
  decided: "Decided",
};

/** Thrash hotspots: things the team keeps changing back and forth (merged change undone by someone else). */
export function ThrashHotspots({ days = 30 }: { days?: number }) {
  const projectId = useAppStore((s) => s.activeProjectId);
  const q = useQuery({
    queryKey: ["conflict-hotspots", projectId, days],
    queryFn: () => apiFetch<{ hotspots: Hotspot[] }>(`/projects/${projectId}/conflict-hotspots?days=${days}`),
    enabled: !!projectId,
  });
  const rows = q.data?.hotspots || [];
  const max = Math.max(2, ...rows.map((r) => r.flips));

  return (
    <div className="cc-card p-5 space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold flex items-center gap-2">
          <ArrowLeftRight className="w-4 h-4 text-amber-500" />
          Back-and-forth hotspots
        </h2>
        <span className="text-[11px] text-[var(--text-muted)]">last {days} days</span>
      </div>
      <p className="text-xs text-[var(--text-muted)]">
        Merged changes that someone else undid. The first undo only notifies; the second sends it to the team.
      </p>
      {rows.length === 0 ? (
        <p className="text-xs text-[var(--text-muted)]">{q.isLoading ? "Loading…" : "Nothing is going back and forth."}</p>
      ) : (
        <div className="space-y-2">
          {rows.map((r) => (
            <div key={r.chain_id} className="flex items-center gap-3 text-xs">
              <div className="w-48 shrink-0 min-w-0">
                <div className="font-semibold truncate" title={r.topic}>{r.topic || "Untitled"}</div>
                <div className="text-[11px] text-[var(--text-muted)] truncate">{r.people.join(" ↔ ")}</div>
              </div>
              <div className="flex-1 h-3 rounded bg-[var(--bg-muted)] overflow-hidden">
                <div
                  className={`h-full ${r.state === "in_conflicts" ? "bg-rose-500" : r.state === "decided" ? "bg-emerald-500" : "bg-amber-500"}`}
                  style={{ width: `${(r.flips / max) * 100}%` }}
                />
              </div>
              <span className="w-14 text-right tabular-nums font-semibold">{r.flips}×</span>
              <span className="w-36 text-right text-[11px] text-[var(--text-muted)]">
                {r.conflict_id ? (
                  <Link href={`/conflicts/${r.conflict_id}`} className="underline hover:text-blue-500">
                    {r.conflict_code} · {STATE_LABEL[r.state]}
                  </Link>
                ) : (
                  STATE_LABEL[r.state]
                )}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
