"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ModalDialog } from "@/components/ModalDialog";
import { RepoConnectForm } from "@/components/RepoConnectForm";
import type { ProjectSummary } from "@/components/AppShell";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

/** Two-step "create project, then connect its repository" dialog. Mounted once in AppShell. */
export function NewProjectWizard({ open, onClose }: { open: boolean; onClose: () => void }) {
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
