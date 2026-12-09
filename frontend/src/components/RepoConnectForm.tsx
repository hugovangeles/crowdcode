"use client";

import { useEffect, useState } from "react";
import { ArrowUp, CheckCircle2, Folder, FolderGit2, FolderOpen, FolderPlus, Github, GitBranch, Home, Loader2, Server, XCircle } from "lucide-react";
import { apiFetch } from "@/lib/api";

export type RepoMode = "github" | "git" | "local_path" | "local_git";

const MODES: Array<{ key: RepoMode; label: string; icon: typeof Github; hint: string }> = [
  {
    key: "local_path",
    label: "Local folder",
    icon: FolderOpen,
    hint: "A folder on the machine running the CrowdCode backend (where the agent runs): an existing git repository, or a folder where CrowdCode creates a new one.",
  },
  {
    key: "github",
    label: "GitHub",
    icon: Github,
    hint: "Cloned onto the backend machine, then the agent pushes task branches and opens pull requests on GitHub.",
  },
  {
    key: "git",
    label: "Other git remote",
    icon: Server,
    hint: "Any https or ssh remote (GitLab, Bitbucket, self-hosted), cloned onto the backend machine.",
  },
  {
    key: "local_git",
    label: "Managed by CrowdCode",
    icon: GitBranch,
    hint: "No remote: CrowdCode keeps a private git repository with a starter codebase.",
  },
];

export interface RepoDraft {
  mode: RepoMode;
  github: string;
  remoteUrl: string;
  localPath: string;
  clonePath: string;
  createRepo: boolean;
  branch: string;
  token: string;
  webhookSecret: string;
}

export const emptyRepoDraft = (mode: RepoMode = "local_path"): RepoDraft => ({
  mode,
  github: "",
  remoteUrl: "",
  localPath: "",
  clonePath: "",
  createRepo: false,
  branch: "",
  token: "",
  webhookSecret: "",
});

/** Request body for /repository/connect or the `repository` field of POST /projects. */
export function repoPayload(d: RepoDraft) {
  const remote = d.mode === "github" || d.mode === "git";
  return {
    provider: d.mode,
    repo_name: d.mode === "github" ? d.github.trim() : "",
    remote_url: d.mode === "git" ? d.remoteUrl.trim() : "",
    local_path: d.mode === "local_path" ? d.localPath.trim() : "",
    clone_path: remote ? d.clonePath.trim() : "",
    create_repo: d.mode === "local_path" && d.createRepo,
    default_branch: d.mode === "local_git" ? "main" : d.branch.trim(),
    access_token: remote ? d.token : "",
    webhook_secret: d.mode === "github" ? d.webhookSecret : "",
  };
}

interface LocalInspect {
  ok: boolean;
  error?: string;
  path?: string;
  branches?: string[];
  current_branch?: string;
  uncommitted_changes?: number;
  origin_url?: string;
  new_repo?: { path: string; exists: boolean; existing_files: number; is_git: boolean } | null;
}

interface BrowseResult {
  path: string;
  parent: string | null;
  home: string;
  is_git: boolean;
  entries: Array<{ name: string; path: string; is_git: boolean }>;
}

/** Folder picker for the backend machine: the browser cannot see absolute paths, the backend can. */
function FolderPicker({
  start,
  onPick,
  onCancel,
}: {
  start: string;
  onPick: (path: string, isNew: boolean) => void;
  onCancel: () => void;
}) {
  const [data, setData] = useState<BrowseResult | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [newName, setNewName] = useState("");

  async function open(path: string) {
    setLoading(true);
    setError("");
    try {
      setData(await apiFetch<BrowseResult>("/local-folders/browse", { method: "POST", body: JSON.stringify({ path }) }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open folder");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    // Start at the typed folder if it exists, else its parent, else home.
    (async () => {
      const candidates = [start.trim(), start.trim().replace(/\/+[^/]*\/?$/, ""), ""].filter((p, i) => i === 2 || p);
      for (const c of candidates) {
        try {
          setData(await apiFetch<BrowseResult>("/local-folders/browse", { method: "POST", body: JSON.stringify({ path: c }) }));
          return;
        } catch {
          /* try the next one */
        }
      }
      setError("Could not open a folder on the backend machine");
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const join = (base: string, name: string) => `${base.replace(/\/+$/, "")}/${name}`;
  const validNew = /^[^/\\]+$/.test(newName.trim()) && !newName.trim().startsWith(".");

  return (
    <div className="mt-2 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-muted)]/40">
      <div className="flex items-center gap-1 px-2 py-1.5 border-b border-[var(--border-subtle)]">
        <button
          type="button"
          title="Up"
          disabled={!data?.parent}
          onClick={() => data?.parent && open(data.parent)}
          className="p-1 rounded hover:bg-[var(--bg-muted)] disabled:opacity-40"
        >
          <ArrowUp className="w-3.5 h-3.5" />
        </button>
        <button
          type="button"
          title="Home"
          onClick={() => open("")}
          className="p-1 rounded hover:bg-[var(--bg-muted)]"
        >
          <Home className="w-3.5 h-3.5" />
        </button>
        <span className="text-[11px] font-mono truncate flex-1" title={data?.path}>
          {data?.path || "…"}
        </span>
        {loading && <Loader2 className="w-3 h-3 animate-spin text-[var(--text-muted)]" />}
      </div>
      <div className="max-h-48 overflow-y-auto py-1">
        {error && <p className="px-3 py-1 text-[11px] text-rose-500">{error}</p>}
        {data && data.entries.length === 0 && (
          <p className="px-3 py-1 text-[11px] text-[var(--text-muted)]">No sub-folders</p>
        )}
        {data?.entries.map((e) => (
          <button
            key={e.path}
            type="button"
            onClick={() => open(e.path)}
            onDoubleClick={() => onPick(e.path, false)}
            className="w-full flex items-center gap-2 px-3 py-1 text-xs text-left hover:bg-[var(--bg-muted)]"
          >
            {e.is_git ? (
              <FolderGit2 className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
            ) : (
              <Folder className="w-3.5 h-3.5 text-[var(--text-muted)] shrink-0" />
            )}
            <span className="truncate">{e.name}</span>
            {e.is_git && <span className="ml-auto text-[10px] text-emerald-600">git</span>}
          </button>
        ))}
      </div>
      <div className="flex items-center gap-2 px-2 py-1.5 border-t border-[var(--border-subtle)]">
        <FolderPlus className="w-3.5 h-3.5 text-[var(--text-muted)] shrink-0" />
        <input
          className="cc-input !py-1 text-xs flex-1"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          placeholder="New folder name (created with a new repo)"
          spellCheck={false}
        />
        <button
          type="button"
          disabled={!data || !validNew}
          onClick={() => data && onPick(join(data.path, newName.trim()), true)}
          className="px-2 py-1 rounded-md border border-[var(--border-subtle)] text-[11px] font-semibold disabled:opacity-40 hover:bg-[var(--bg-muted)]"
        >
          Use new folder
        </button>
      </div>
      <div className="flex justify-end gap-2 px-2 py-1.5 border-t border-[var(--border-subtle)]">
        <button type="button" onClick={onCancel} className="px-2 py-1 rounded-md text-[11px]">
          Cancel
        </button>
        <button
          type="button"
          disabled={!data}
          onClick={() => data && onPick(data.path, false)}
          className="px-3 py-1 rounded-md bg-blue-600 text-white text-[11px] font-semibold disabled:opacity-50"
        >
          Select this folder
        </button>
      </div>
    </div>
  );
}

/** Checks a local folder on the backend machine while the user types (debounced). */
function useLocalInspect(path: string, enabled: boolean) {
  const [state, setState] = useState<{ loading: boolean; result: LocalInspect | null }>({ loading: false, result: null });
  useEffect(() => {
    const p = path.trim();
    if (!enabled || !p) {
      setState({ loading: false, result: null });
      return;
    }
    let cancelled = false;
    setState((s) => ({ ...s, loading: true }));
    const t = setTimeout(async () => {
      try {
        const r = await apiFetch<LocalInspect>("/repositories/inspect-local", {
          method: "POST",
          body: JSON.stringify({ local_path: p }),
        });
        if (!cancelled) setState({ loading: false, result: r });
      } catch (err) {
        if (!cancelled)
          setState({ loading: false, result: { ok: false, error: err instanceof Error ? err.message : "Check failed" } });
      }
    }, 400);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [path, enabled]);
  return state;
}

/** The repository inputs, without a form or submit button, so they can sit inside another form. */
export function RepoFields({ value, onChange }: { value: RepoDraft; onChange: (d: RepoDraft) => void }) {
  const set = (patch: Partial<RepoDraft>) => onChange({ ...value, ...patch });
  const mode = value.mode;
  const active = MODES.find((m) => m.key === mode)!;
  const inspect = useLocalInspect(value.localPath, mode === "local_path");
  const info = inspect.result;
  const branches = info?.ok ? info.branches || [] : [];
  const newRepo = !info?.ok ? info?.new_repo : null;
  const [picking, setPicking] = useState(false);

  // createRepo only makes sense while the folder is not a usable repository yet.
  useEffect(() => {
    if (mode !== "local_path" || !info) return;
    if (info.ok && value.createRepo) onChange({ ...value, createRepo: false });
    if (!info.ok && !info.new_repo && value.createRepo) onChange({ ...value, createRepo: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [info]);

  // Default the protected branch to the folder's current branch once it is known.
  useEffect(() => {
    if (mode === "local_path" && info?.ok && (!value.branch || !branches.includes(value.branch))) {
      onChange({ ...value, branch: info.current_branch || branches[0] || "" });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [info]);

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-2">
        {MODES.map((m) => {
          const Icon = m.icon;
          return (
            <button
              key={m.key}
              type="button"
              onClick={() => set({ mode: m.key, branch: "" })}
              className={`flex items-center gap-2 px-3 py-2 rounded-lg border text-xs font-semibold text-left ${
                mode === m.key
                  ? "border-blue-500 bg-blue-500/10 text-blue-700 dark:text-blue-300"
                  : "border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
              }`}
            >
              <Icon className="w-4 h-4 shrink-0" />
              {m.label}
            </button>
          );
        })}
      </div>
      <p className="text-xs text-[var(--text-muted)]">{active.hint}</p>

      {mode === "local_path" && (
        <div>
          <label className="block text-xs font-medium mb-1">Folder on the backend machine</label>
          <div className="flex gap-2">
            <input
              className="cc-input font-mono flex-1"
              required
              value={value.localPath}
              onChange={(e) => set({ localPath: e.target.value })}
              placeholder="/Users/you/code/my-app"
              spellCheck={false}
            />
            <button
              type="button"
              onClick={() => setPicking((v) => !v)}
              className="shrink-0 inline-flex items-center gap-1 px-3 rounded-md border border-[var(--border-subtle)] text-xs font-semibold hover:bg-[var(--bg-muted)]"
            >
              <FolderOpen className="w-3.5 h-3.5" />
              Browse…
            </button>
          </div>
          {picking && (
            <FolderPicker
              start={value.localPath}
              onCancel={() => setPicking(false)}
              onPick={(path, isNew) => {
                setPicking(false);
                onChange({ ...value, localPath: path, createRepo: isNew, branch: isNew ? "" : value.branch });
              }}
            />
          )}
          <div className="text-[11px] mt-1 min-h-[16px]">
            {inspect.loading && (
              <span className="inline-flex items-center gap-1 text-[var(--text-muted)]">
                <Loader2 className="w-3 h-3 animate-spin" /> Checking folder…
              </span>
            )}
            {!inspect.loading && info && !info.ok && !newRepo && (
              <span className="inline-flex items-start gap-1 text-rose-500">
                <XCircle className="w-3 h-3 mt-0.5 shrink-0" /> {info.error}
              </span>
            )}
            {!inspect.loading && newRepo && (
              <div className="space-y-1">
                <span className={`inline-flex items-start gap-1 ${value.createRepo ? "text-[var(--text-muted)]" : "text-amber-600"}`}>
                  <XCircle className="w-3 h-3 mt-0.5 shrink-0" />
                  {newRepo.exists ? (newRepo.is_git ? "Git repository with no commits yet." : "Not a git repository yet.") : "This folder does not exist yet."}
                </span>
                <label className="flex items-start gap-2 text-xs text-[var(--text-primary)] cursor-pointer">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={value.createRepo}
                    onChange={(e) => set({ createRepo: e.target.checked })}
                  />
                  <span>
                    Create a new git repository here
                    <span className="block text-[11px] text-[var(--text-muted)]">
                      {!newRepo.exists
                        ? "The folder is created, with a README as the first commit."
                        : newRepo.existing_files
                          ? `The ${newRepo.existing_files} file(s) already in it become the first commit (.gitignore is respected).`
                          : "The folder is empty: a README becomes the first commit."}
                    </span>
                  </span>
                </label>
              </div>
            )}
            {!inspect.loading && info?.ok && (
              <span
                className={`inline-flex items-start gap-1 ${
                  info.uncommitted_changes ? "text-amber-600" : "text-emerald-600"
                }`}
              >
                <CheckCircle2 className="w-3 h-3 mt-0.5 shrink-0" />
                <span>
                  Git repository found · on <b>{info.current_branch}</b>
                  {info.origin_url ? ` · origin ${info.origin_url}` : ""}
                  {info.uncommitted_changes
                    ? ` · ${info.uncommitted_changes} uncommitted change(s): commit or stash them before connecting`
                    : " · clean"}
                </span>
              </span>
            )}
            {!info && !inspect.loading && (
              <span className="text-[var(--text-muted)]">
                Must be a git repository with at least one commit and no uncommitted changes. The agent works in
                separate worktrees and merges approved work into the branch below, in this folder.
              </span>
            )}
          </div>
        </div>
      )}

      {mode === "github" && (
        <div>
          <label className="block text-xs font-medium mb-1">GitHub repository</label>
          <input
            className="cc-input font-mono"
            required
            value={value.github}
            onChange={(e) => set({ github: e.target.value })}
            placeholder="https://github.com/acme/billing-engine or acme/billing-engine"
            spellCheck={false}
          />
        </div>
      )}

      {mode === "git" && (
        <div>
          <label className="block text-xs font-medium mb-1">Remote URL</label>
          <input
            className="cc-input font-mono"
            required
            value={value.remoteUrl}
            onChange={(e) => set({ remoteUrl: e.target.value })}
            placeholder="https://gitlab.com/acme/app.git or git@host:acme/app.git"
            spellCheck={false}
          />
        </div>
      )}

      {(mode === "github" || mode === "git") && (
        <>
          <div>
            <label className="block text-xs font-medium mb-1">Clone into (optional)</label>
            <input
              className="cc-input font-mono"
              value={value.clonePath}
              onChange={(e) => set({ clonePath: e.target.value })}
              placeholder="/Users/you/code/billing-engine  (empty = CrowdCode's data folder)"
              spellCheck={false}
            />
            <p className="text-[11px] text-[var(--text-muted)] mt-1">
              A new or empty folder on the backend machine. The agent reads and writes this clone.
            </p>
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">
              {mode === "github" ? "Personal access token" : "Access token (https only)"}
            </label>
            <input
              type="password"
              className="cc-input"
              value={value.token}
              onChange={(e) => set({ token: e.target.value })}
              placeholder={mode === "github" ? "github_pat_… (needs Contents + Pull requests: read and write)" : ""}
              autoComplete="off"
            />
            <p className="text-[11px] text-[var(--text-muted)] mt-1">
              Optional for public or ssh repos. Without a token the agent cannot push over https. Stored encrypted.
            </p>
          </div>
          {mode === "github" && (
            <div>
              <label className="block text-xs font-medium mb-1">Webhook secret (optional)</label>
              <input
                type="password"
                className="cc-input"
                value={value.webhookSecret}
                onChange={(e) => set({ webhookSecret: e.target.value })}
                autoComplete="off"
              />
            </div>
          )}
        </>
      )}

      {mode !== "local_git" && (
        <div>
          <label className="block text-xs font-medium mb-1">Protected branch the agent merges into</label>
          {mode === "local_path" && branches.length > 0 ? (
            <select className="cc-select font-mono" value={value.branch} onChange={(e) => set({ branch: e.target.value })}>
              {branches.map((b) => (
                <option key={b} value={b}>
                  {b}
                  {b === info?.current_branch ? " (current)" : ""}
                </option>
              ))}
            </select>
          ) : (
            <input
              className="cc-input font-mono"
              value={value.branch}
              onChange={(e) => set({ branch: e.target.value })}
              placeholder={
                mode === "local_path" ? (value.createRepo ? "main" : "the folder's current branch") : "the remote's default branch"
              }
            />
          )}
        </div>
      )}
    </div>
  );
}

export interface ConnectedRepo {
  provider: string;
  repo_name: string;
  remote_url: string;
  local_path: string;
  default_branch: string;
  connection_status: string;
  is_connected: boolean;
}

/** Connects (or changes) an existing project's repository through the backend, which clones/validates it. */
export function RepoConnectForm({
  projectId,
  onConnected,
  submitLabel = "Connect repository",
}: {
  projectId: string;
  projectSlug?: string;
  onConnected: (repo: ConnectedRepo) => void;
  submitLabel?: string;
}) {
  const [draft, setDraft] = useState<RepoDraft>(emptyRepoDraft());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const repo = await apiFetch<ConnectedRepo>(`/projects/${projectId}/repository/connect`, {
        method: "POST",
        body: JSON.stringify(repoPayload(draft)),
      });
      setDraft((d) => ({ ...d, token: "", webhookSecret: "" }));
      onConnected(repo);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connection failed");
    } finally {
      setBusy(false);
    }
  }

  const remote = draft.mode === "github" || draft.mode === "git";
  return (
    <form onSubmit={submit} className="space-y-4">
      <RepoFields value={draft} onChange={setDraft} />
      {error && <p className="text-xs text-rose-500 whitespace-pre-wrap">{error}</p>}
      <div className="flex justify-end">
        <button
          type="submit"
          disabled={busy}
          className="px-4 py-1.5 rounded-md bg-blue-600 hover:bg-blue-700 disabled:opacity-60 text-white text-sm font-semibold"
        >
          {busy ? (remote ? "Verifying and cloning…" : "Connecting…") : submitLabel}
        </button>
      </div>
    </form>
  );
}

export function describeRepo(repo: Partial<ConnectedRepo> | undefined | null) {
  if (!repo) return { label: "Not connected", detail: "", ok: false };
  switch (repo.provider) {
    case "github":
      return {
        label: `GitHub · ${repo.repo_name}`,
        detail: repo.connection_status === "connected" ? "Agent can push and open PRs" : "Read-only: add a token so the agent can push",
        ok: repo.connection_status === "connected",
      };
    case "git":
      return {
        label: repo.remote_url || repo.repo_name || "git remote",
        detail: repo.connection_status === "connected" ? "Agent pushes to this remote" : "Read-only: add a token so the agent can push",
        ok: repo.connection_status === "connected",
      };
    case "local_path":
      return { label: repo.local_path || "", detail: "Local folder on the backend machine", ok: true };
    default:
      return {
        label: repo.repo_name || "Managed repository",
        detail: "Managed by CrowdCode, no remote connected yet",
        ok: false,
      };
  }
}
