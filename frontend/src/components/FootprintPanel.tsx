"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { apiFetch } from "@/lib/api";

type Footprint = {
  repo_ref: string;
  keywords: string[];
  files: Array<{ path: string; score: number; reasons: string[]; line: number }>;
  symbols: Array<{ name: string; kind: string; path: string; line: number }>;
  apis: Array<{ method: string; route: string; path: string; line: number }>;
  tables: Array<{ name: string; path: string; line: number }>;
  invariants: string[];
  explorer: string;
  notes: string;
};

export function FootprintPanel({ intentId }: { intentId: string }) {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["footprint", intentId],
    queryFn: () => apiFetch<{ footprint: Footprint | null }>(`/intents/${intentId}/footprint`),
  });

  async function rebuild() {
    await apiFetch(`/intents/${intentId}/footprint`, { method: "POST" });
    qc.invalidateQueries({ queryKey: ["footprint", intentId] });
  }

  const fp = q.data?.footprint;
  if (q.isLoading) return <p className="text-xs text-[var(--text-muted)]">Loading footprint...</p>;

  return (
    <div className="space-y-3 text-xs">
      <div className="flex items-center justify-between gap-2">
        <p className="text-[var(--text-muted)]">
          L2 impact footprint: what this intent will touch, read from the repository before any code is written.
          {fp && <> Explored at <code>{fp.repo_ref.slice(0, 8)}</code> by {fp.explorer}.</>}
        </p>
        <button
          type="button"
          onClick={rebuild}
          className="inline-flex items-center gap-1 px-2 py-1 rounded border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] shrink-0"
        >
          <RefreshCw className="w-3 h-3" /> Re-explore
        </button>
      </div>
      {!fp && <p>No footprint yet. Re-explore to build one.</p>}
      {fp && (
        <>
          {fp.notes && <p className="text-amber-600 dark:text-amber-400">{fp.notes}</p>}
          <div>
            <span className="font-semibold">Keywords:</span> {fp.keywords.join(", ") || "—"}
          </div>
          <Section title={`Files (${fp.files.length})`}>
            {fp.files.map((f) => (
              <li key={f.path}>
                <code>{f.path}:{f.line}</code> <span className="text-[var(--text-muted)]">score {f.score} · {f.reasons.join(", ")}</span>
              </li>
            ))}
          </Section>
          <Section title={`Symbols (${fp.symbols.length})`}>
            {fp.symbols.map((s) => (
              <li key={`${s.path}:${s.name}`}>
                <code>{s.name}</code> <span className="text-[var(--text-muted)]">{s.kind} · {s.path}:{s.line}</span>
              </li>
            ))}
          </Section>
          <Section title={`API routes (${fp.apis.length})`}>
            {fp.apis.map((a) => (
              <li key={`${a.method}${a.route}${a.path}`}>
                <code>{a.method} {a.route}</code> <span className="text-[var(--text-muted)]">{a.path}:{a.line}</span>
              </li>
            ))}
          </Section>
          <Section title={`Tables (${fp.tables.length})`}>
            {fp.tables.map((t) => (
              <li key={`${t.name}${t.path}`}>
                <code>{t.name}</code> <span className="text-[var(--text-muted)]">{t.path}:{t.line}</span>
              </li>
            ))}
          </Section>
          {fp.invariants.length > 0 && (
            <Section title="Invariants this intent assumes or changes">
              {fp.invariants.map((inv) => (
                <li key={inv}>{inv}</li>
              ))}
            </Section>
          )}
        </>
      )}
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <div className="font-semibold mb-1">{title}</div>
      <ul className="space-y-0.5 pl-4 list-disc">{children}</ul>
    </div>
  );
}
