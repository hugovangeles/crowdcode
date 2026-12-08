"use client";

import { useState } from "react";
import { FolderOpen, Github, GitBranch, Server } from "lucide-react";
import { apiFetch } from "@/lib/api";

type Mode = "github" | "git" | "local_path" | "local_git";

const MODES: Array<{ key: Mode; label: string; icon: typeof Github; hint: string }> = [
  {
    key: "github",
    label: "GitHub",
    icon: Github,
    hint: "The agent clones the repo, pushes task branches and opens pull requests on GitHub.",
  },
  {
    key: "git",
    label: "Other git remote",
    icon: Server,
    hint: "Any https or ssh remote (GitLab, Bitbucket, self-hosted). Branches are pushed with git.",
  },
  {
    key: "local_path",
    label: "Local folder",
    icon: FolderOpen,
    hint: "An existing git repository on the machine running the CrowdCode backend.",
  },
  {
    key: "local_git",
    label: "Managed by CrowdCode",
    icon: GitBranch,
    hint: "No remote: CrowdCode keeps a private git repository with a starter codebase.",
  },
];

export interface ConnectedRepo {
  provider: string;
  repo_name: string;
  remote_url: string;
  local_path: string;
  default_branch: string;
  connection_status: string;
  is_connected: boolean;
}

/** Connects the project's repository through the backend, which really clones/validates it. */
export function RepoConnectForm({
  projectId,
  projectSlug,
  onConnected,
  submitLabel = "Connect repository",
}: {
  projectId: string;
  projectSlug?: string;
  onConnected: (repo: ConnectedRepo) => void;
  submitLabel?: string;
}) {
  const [mode, setMode] = useState<Mode>("github");
  const [repoName, setRepoName] = useState("");
  const [remoteUrl, setRemoteUrl] = useState("");
  const [localPath, setLocalPath] = useState("");
  const [branch, setBranch] = useState("main");
  const [token, setToken] = useState("");
  const [webhookSecret, setWebhookSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    let name = mode === "github" ? repoName.trim() : "";
    if (mode === "git" && !name) name = remoteUrl.replace(/\.git$/, "").split(/[/:]/).slice(-2).join("/");
    if (mode === "local_path" && !name) name = localPath.replace(/\/+$/, "").split("/").pop() || "";
    if (mode === "local_git") name = `crowdcode/${projectSlug || "project"}`;
    setBusy(true);
    try {
      const repo = await apiFetch<ConnectedRepo>(`/projects/${projectId}/repository/connect`, {
        method: "POST",
        body: JSON.stringify({
          provider: mode,
          repo_name: name,
          remote_url: mode === "git" ? remoteUrl.trim() : "",
          local_path: mode === "local_path" ? localPath.trim() : "",
          default_branch: branch.trim() || "main",
          access_token: mode === "github" || mode === "git" ? token : "",
          webhook_secret: mode === "github" ? webhookSecret : "",
        }),
      });
      setToken("");
      setWebhookSecret("");
      onConnected(repo);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connection failed");
    } finally {
      setBusy(false);
    }
  }

  const active = MODES.find((m) => m.key === mode)!;

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="grid grid-cols-2 gap-2">
        {MODES.map((m) => {
          const Icon = m.icon;
          return (
            <button
              key={m.key}
              type="button"
              onClick={() => {
                setMode(m.key);
                setError("");
              }}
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

      {mode === "github" && (
        <>
          <div>
            <label className="block text-xs font-medium mb-1">Repository (owner/name)</label>
            <input
              className="cc-input"
              required
              value={repoName}
              onChange={(e) => setRepoName(e.target.value)}
              placeholder="acme/billing-engine"
            />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Personal access token</label>
            <input
              type="password"
              className="cc-input"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="github_pat_… (needs Contents + Pull requests: read and write)"
              autoComplete="off"
            />
            <p className="text-[11px] text-[var(--text-muted)] mt-1">
              Checked against GitHub before saving, then stored encrypted. Without a token the repo is read-only and the
              agent cannot push.
            </p>
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Webhook secret (optional)</label>
            <input
              type="password"
              className="cc-input"
              value={webhookSecret}
              onChange={(e) => setWebhookSecret(e.target.value)}
              autoComplete="off"
            />
          </div>
        </>
      )}

      {mode === "git" && (
        <>
          <div>
            <label className="block text-xs font-medium mb-1">Remote URL</label>
            <input
              className="cc-input"
              required
              value={remoteUrl}
              onChange={(e) => setRemoteUrl(e.target.value)}
              placeholder="https://gitlab.com/acme/app.git or git@host:acme/app.git"
            />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Access token (https only)</label>
            <input
              type="password"
              className="cc-input"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              autoComplete="off"
            />
          </div>
        </>
      )}

      {mode === "local_path" && (
        <div>
          <label className="block text-xs font-medium mb-1">Absolute folder path</label>
          <input
            className="cc-input font-mono"
            required
            value={localPath}
            onChange={(e) => setLocalPath(e.target.value)}
            placeholder="/Users/you/code/my-app"
          />
          <p className="text-[11px] text-[var(--text-muted)] mt-1">
            Must be a git repository with at least one commit and no uncommitted changes. The agent works in separate
            worktrees and merges approved work into the branch below, in this folder. Development servers only.
          </p>
        </div>
      )}

      {mode !== "local_git" && (
        <div>
          <label className="block text-xs font-medium mb-1">Protected branch the agent merges into</label>
          <input className="cc-input font-mono" value={branch} onChange={(e) => setBranch(e.target.value)} />
        </div>
      )}

      {error && <p className="text-xs text-rose-500 whitespace-pre-wrap">{error}</p>}

      <div className="flex justify-end">
        <button
          type="submit"
          disabled={busy}
          className="px-4 py-1.5 rounded-md bg-blue-600 hover:bg-blue-700 disabled:opacity-60 text-white text-sm font-semibold"
        >
          {busy ? (mode === "github" || mode === "git" ? "Verifying and cloning…" : "Connecting…") : submitLabel}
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
