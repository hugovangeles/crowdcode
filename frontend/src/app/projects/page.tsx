"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell, ProjectSummary } from "@/components/AppShell";
import { ModalDialog } from "@/components/ModalDialog";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function ProjectsPage() {
  const qc = useQueryClient();
  const { activeProjectId, setActiveProjectId } = useAppStore();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [orgId, setOrgId] = useState("");
  const [error, setError] = useState("");

  const orgs = useQuery({
    queryKey: ["organizations"],
    queryFn: () => apiFetch<Array<{ id: string; name: string; slug: string }>>("/organizations"),
  });

  const projects = useQuery({
    queryKey: ["projects"],
    queryFn: () => apiFetch<ProjectSummary[]>("/projects"),
  });

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    const targetOrg = orgId || orgs.data?.[0]?.id;
    if (!targetOrg) return;
    try {
      const created = await apiFetch<ProjectSummary>("/projects", {
        method: "POST",
        body: JSON.stringify({ organization_id: targetOrg, name, description }),
      });
      setActiveProjectId(created.id);
      setOpen(false);
      setName("");
      setDescription("");
      qc.invalidateQueries({ queryKey: ["projects"] });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create project");
    }
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-5">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="text-xl font-bold">Projects</h1>
              <p className="text-sm text-[var(--text-muted)]">
                Each project maintains isolated Project State, Intents, Conflicts, Decisions, and Git governance.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setOpen(true)}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold"
            >
              <Plus className="w-4 h-4" />
              New Project
            </button>
          </div>

          <div className="grid md:grid-cols-2 gap-4">
            {(projects.data || []).map((p) => (
              <div
                key={p.id}
                className={`cc-card p-5 space-y-3 ${
                  activeProjectId === p.id ? "ring-2 ring-blue-500" : ""
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h2 className="font-semibold text-base">{p.name}</h2>
                    <div className="text-xs text-[var(--text-muted)]">slug: {p.slug}</div>
                  </div>
                  <StatusBadge value={p.status} />
                </div>
                <p className="text-sm text-[var(--text-muted)]">{p.description || "No description provided."}</p>
                <div className="flex items-center justify-between pt-2 border-t border-[var(--border-subtle)] text-xs">
                  <span className="text-[var(--text-muted)]">
                    Protected branch: <code>{p.canonical_branch}</code>
                  </span>
                  <button
                    type="button"
                    onClick={() => setActiveProjectId(p.id)}
                    className={`px-3 py-1 rounded-md font-medium ${
                      activeProjectId === p.id
                        ? "bg-blue-600 text-white"
                        : "border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                    }`}
                  >
                    {activeProjectId === p.id ? "Active Workspace" : "Switch To Project"}
                  </button>
                </div>
              </div>
            ))}
          </div>

          <ModalDialog open={open} onClose={() => setOpen(false)} title="Create New CrowdCode Project">
            <form onSubmit={handleCreate} className="space-y-4">
              <div>
                <label className="block text-xs font-medium mb-1">Organization</label>
                <select
                  className="cc-select"
                  value={orgId || orgs.data?.[0]?.id || ""}
                  onChange={(e) => setOrgId(e.target.value)}
                >
                  {(orgs.data || []).map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium mb-1">Project Name</label>
                <input
                  className="cc-input"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Billing Engine v2"
                />
              </div>
              <div>
                <label className="block text-xs font-medium mb-1">Description</label>
                <textarea
                  className="cc-textarea"
                  rows={3}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Canonical description and scope..."
                />
              </div>
              {error && <p className="text-xs text-rose-500">{error}</p>}
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  className="px-3 py-1.5 rounded-md border border-[var(--border-subtle)] text-sm"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 rounded-md bg-blue-600 text-white text-sm font-semibold"
                >
                  Create Project
                </button>
              </div>
            </form>
          </ModalDialog>
        </div>
      </AppShell>
    </AuthGate>
  );
}
