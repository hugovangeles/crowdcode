"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ModalDialog } from "@/components/ModalDialog";
import { emptyRepoDraft, RepoFields, repoPayload, type RepoDraft } from "@/components/RepoConnectForm";
import type { ProjectSummary } from "@/components/AppShell";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

/**
 * "New project" dialog. The repository is part of creation: the agent reads and writes a checkout on the
 * backend machine, so the user points at a local folder (or a remote to clone there) up front. The backend
 * validates it in the same request and creates nothing if it fails.
 */
export function NewProjectWizard({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [repo, setRepo] = useState<RepoDraft>(emptyRepoDraft("local_path"));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  function close() {
    setName("");
    setDescription("");
    setRepo(emptyRepoDraft("local_path"));
    setError("");
    onClose();
  }

  async function createProject(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const p = await apiFetch<ProjectSummary>("/projects", {
        method: "POST",
        body: JSON.stringify({ name, description, repository: repoPayload(repo) }),
      });
      setActiveProjectId(p.id);
      qc.invalidateQueries({ queryKey: ["projects"] });
      qc.invalidateQueries({ queryKey: ["repo"] });
      close();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create project");
    } finally {
      setBusy(false);
    }
  }

  const cloning = repo.mode === "github" || repo.mode === "git";
  return (
    <ModalDialog open={open} onClose={close} title="New project">
      <form onSubmit={createProject} className="space-y-4">
        <div>
          <label className="block text-xs font-medium mb-1">Project name</label>
          <input className="cc-input" required value={name} onChange={(e) => setName(e.target.value)} placeholder="Billing Engine v2" />
        </div>
        <div>
          <label className="block text-xs font-medium mb-1">Description</label>
          <textarea
            className="cc-textarea"
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What the project is and its scope"
          />
        </div>
        <div className="pt-3 border-t border-[var(--border-subtle)]">
          <div className="text-xs font-semibold mb-1">Repository</div>
          <p className="text-[11px] text-[var(--text-muted)] mb-3">
            The Central Coding Agent reads and writes this repository on the machine running CrowdCode. Each approved
            decision is implemented on its own branch and merged into the protected branch only through the merge gate.
          </p>
          <RepoFields value={repo} onChange={setRepo} />
        </div>
        {error && <p className="text-xs text-rose-500 whitespace-pre-wrap">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={close} className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] text-sm">
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy}
            className="px-4 py-1.5 rounded-md bg-blue-600 disabled:opacity-60 text-white text-sm font-semibold"
          >
            {busy ? (cloning ? "Cloning and creating…" : "Creating…") : "Create project"}
          </button>
        </div>
      </form>
    </ModalDialog>
  );
}
