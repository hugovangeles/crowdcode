"use client";

import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BookText, Pencil } from "lucide-react";
import { apiFetch } from "@/lib/api";

type Row = Record<string, any>;

/**
 * The project's standing rules (like CLAUDE.md). This card is the only place
 * where the rule is edited; Settings links here.
 */
export function ProjectRuleCard({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  const detail = useQuery({
    queryKey: ["project-detail", projectId],
    queryFn: () => apiFetch<Row>(`/projects/${projectId}`),
  });
  const settings: Row = detail.data?.settings || {};
  // Same roles the backend checks before it accepts a change to the rule.
  const roles: string[] = detail.data?.your_roles || [];
  const canEdit = roles.includes("project_admin") || roles.includes("organization_owner");
  const savedRule: string = settings.project_rule ?? "";
  const editing = draft !== null;
  const dirty = editing && draft !== savedRule;

  useEffect(() => {
    setDraft(null);
    setMsg("");
    setError("");
  }, [projectId]);

  async function save() {
    if (draft === null) return;
    setSaving(true);
    setError("");
    setMsg("");
    try {
      await apiFetch(`/projects/${projectId}`, { method: "PATCH", body: JSON.stringify({ project_rule: draft }) });
      await qc.invalidateQueries({ queryKey: ["project-detail", projectId] });
      setDraft(null);
      setMsg("Saved. Every agent now receives the updated rule.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setSaving(false);
    }
  }

  async function sync() {
    setError("");
    setMsg("Syncing…");
    try {
      const res = await apiFetch<Row>(`/projects/${projectId}/project-rule/sync`, { method: "POST" });
      if (!res.synced) setMsg(`Not synced: ${res.reason}`);
      else if (!res.changed) setMsg(`AGENTS.md on ${res.branch} already matches the project rule.`);
      else
        setMsg(
          `Committed AGENTS.md to ${res.branch} (${String(res.commit_sha).slice(0, 8)})` +
            (res.pushed ? " and pushed." : res.push_error ? `; push failed: ${res.push_error}` : ".")
        );
      qc.invalidateQueries({ queryKey: ["project-detail", projectId] });
    } catch (err) {
      setMsg("");
      setError(err instanceof Error ? err.message : "Sync failed");
    }
  }

  return (
    <section id="project-rule" className="cc-card scroll-mt-20">
      <div className="px-4 pt-4 pb-2 flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold flex items-center gap-1.5">
            <BookText className="w-4 h-4 text-blue-500" />
            Project rule
          </h2>
          <p className="text-xs text-[var(--text-muted)] mt-0.5 max-w-3xl">
            Standing rules for this project, like CLAUDE.md. Every CrowdCode agent receives them, the draft check warns when a
            prompt contradicts them, and syncing writes them to <code>AGENTS.md</code> so opencode reads them too.
          </p>
        </div>
        {canEdit && !editing && (
          <button
            type="button"
            onClick={() => {
              setDraft(savedRule);
              setMsg("");
              setError("");
            }}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-xs font-semibold shrink-0"
          >
            <Pencil className="w-3.5 h-3.5" />
            {savedRule.trim() ? "Edit" : "Add rule"}
          </button>
        )}
      </div>

      <div className="px-4 pb-4 space-y-3">
        {editing ? (
          <textarea
            className="cc-textarea font-mono text-xs"
            rows={10}
            autoFocus
            placeholder={"- All API endpoints must require authentication.\n- Never store personal data in logs."}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
        ) : detail.isLoading ? (
          <div className="h-16 rounded-md bg-[var(--bg-muted)] animate-pulse" />
        ) : savedRule.trim() ? (
          <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed rounded-md bg-[var(--bg-muted)] p-3 max-h-64 overflow-y-auto">
            {savedRule}
          </pre>
        ) : (
          <p className="text-xs text-[var(--text-muted)] py-2">
            No project rule yet.{" "}
            {canEdit ? "Add one so every agent follows the same standards." : "A project admin can add one."}
          </p>
        )}

        {(editing || (canEdit && savedRule.trim()) || msg || error) && (
          <div className="flex flex-wrap items-center gap-2">
            {editing ? (
              <>
                <button
                  type="button"
                  disabled={!dirty || saving}
                  onClick={save}
                  className="px-3 py-1.5 rounded-md bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold disabled:opacity-50"
                >
                  {saving ? "Saving…" : "Save rule"}
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => setDraft(null)}
                  className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-xs font-semibold disabled:opacity-50"
                >
                  Cancel
                </button>
              </>
            ) : (
              canEdit &&
              savedRule.trim() && (
                <button
                  type="button"
                  onClick={sync}
                  className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-xs font-semibold"
                >
                  Sync to AGENTS.md
                </button>
              )
            )}
            {!editing && settings.project_rule_synced_sha && (
              <span className="text-[11px] text-[var(--text-muted)]">
                Last synced commit <code>{String(settings.project_rule_synced_sha).slice(0, 8)}</code>
              </span>
            )}
            {msg && <span className="text-xs">{msg}</span>}
            {error && <span className="text-xs text-rose-600 dark:text-rose-400">{error}</span>}
          </div>
        )}
      </div>
    </section>
  );
}
