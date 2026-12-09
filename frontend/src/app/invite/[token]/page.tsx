"use client";

import { useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderGit2, Loader2, UserPlus, XCircle } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { API_BASE, apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";
import { roleLabel } from "@/lib/roles";

interface InvitePreview {
  state: "active" | "revoked" | "expired" | "used_up";
  message: string;
  project: { name: string; description: string } | null;
  workspace: string | null;
  invited_by: string | null;
  roles: string[];
  expires_at: string | null;
}

interface AcceptResult {
  status: "joined" | "roles_added" | "already_member";
  project_id: string;
  project_name: string;
  roles: string[];
}

async function fetchPreview(token: string): Promise<InvitePreview | { notFound: string }> {
  const res = await fetch(`${API_BASE}/invites/${encodeURIComponent(token)}`);
  if (res.status === 404) {
    const body = await res.json().catch(() => ({}));
    return { notFound: body.detail || "This invite link is not valid." };
  }
  if (!res.ok) throw new Error(`Server returned ${res.status}`);
  return res.json();
}

function InviteSummary({ preview }: { preview: InvitePreview }) {
  return (
    <div>
      <div className="flex items-center gap-2 mb-6">
        <FolderGit2 className="w-5 h-5 text-blue-600 dark:text-blue-400" />
        <span className="font-bold tracking-tight">CrowdCode</span>
      </div>
      <div className="w-10 h-10 rounded-lg bg-blue-500/10 text-blue-600 dark:text-blue-400 inline-flex items-center justify-center mb-4">
        <UserPlus className="w-5 h-5" />
      </div>
      <h1 className="text-2xl font-bold tracking-tight leading-tight mb-2">
        You&apos;re invited to join {preview.project?.name}
      </h1>
      <p className="text-sm text-[var(--text-muted)] mb-5 leading-relaxed">
        {preview.invited_by ? `${preview.invited_by} invited you` : "You were invited"}
        {preview.workspace ? ` to a project in the ${preview.workspace} workspace` : ""}. Sign in, or create an
        account, and you&apos;ll be added to the project right away.
      </p>
      {preview.project?.description && (
        <p className="text-sm mb-5 p-3 rounded-lg bg-[var(--bg-muted)]">{preview.project.description}</p>
      )}
      <dl className="text-sm space-y-2">
        <div className="flex gap-2">
          <dt className="text-[var(--text-muted)] w-24 shrink-0">Your role</dt>
          <dd className="font-medium">{preview.roles.map(roleLabel).join(", ")}</dd>
        </div>
        {preview.expires_at && (
          <div className="flex gap-2">
            <dt className="text-[var(--text-muted)] w-24 shrink-0">Link expires</dt>
            <dd>{new Date(preview.expires_at).toLocaleString()}</dd>
          </div>
        )}
      </dl>
    </div>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen flex items-center justify-center p-6">
      <div className="cc-card p-6 w-full max-w-md">{children}</div>
    </div>
  );
}

function JoinStep({ token, preview, signedInHere }: { token: string; preview: InvitePreview; signedInHere: boolean }) {
  const router = useRouter();
  const qc = useQueryClient();
  const user = useAppStore((s) => s.user);
  const logout = useAppStore((s) => s.logout);
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const started = useRef(false);

  async function join() {
    setBusy(true);
    setError("");
    try {
      const res = await apiFetch<AcceptResult>(`/invites/${encodeURIComponent(token)}/accept`, { method: "POST" });
      setActiveProjectId(res.project_id);
      await qc.invalidateQueries();
      router.replace("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not join the project.");
      setBusy(false);
    }
  }

  // Someone who just signed in or registered on this page came here to join: do it for them.
  useEffect(() => {
    if (signedInHere && !started.current) {
      started.current = true;
      void join();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedInHere]);

  if (signedInHere && !error) {
    return (
      <Centered>
        <div className="flex items-center gap-2 text-sm">
          <Loader2 className="w-4 h-4 animate-spin" /> Joining {preview.project?.name}…
        </div>
      </Centered>
    );
  }

  return (
    <Centered>
      <h1 className="text-lg font-bold mb-1">Join {preview.project?.name}</h1>
      <p className="text-sm text-[var(--text-muted)] mb-4">
        {preview.invited_by ? `${preview.invited_by} invited you` : "You were invited"} as{" "}
        <span className="font-medium">{preview.roles.map(roleLabel).join(", ")}</span>.
      </p>
      <p className="text-sm mb-4">
        You&apos;re signed in as <span className="font-medium">{user?.full_name}</span>{" "}
        <span className="font-mono text-xs text-[var(--text-muted)]">@{user?.username}</span>.
      </p>
      {error && (
        <div className="p-2.5 mb-4 rounded-md bg-rose-500/10 border border-rose-500/30 text-rose-600 dark:text-rose-400 text-xs">
          {error}
        </div>
      )}
      <div className="flex items-center justify-between gap-3">
        <button
          type="button"
          onClick={() => logout()}
          className="text-xs text-[var(--text-muted)] hover:underline"
        >
          Use a different account
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={join}
          className="px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold disabled:opacity-60"
        >
          {busy ? "Joining…" : "Join project"}
        </button>
      </div>
    </Centered>
  );
}

export default function InvitePage() {
  const params = useParams<{ token: string }>();
  const token = decodeURIComponent(params.token || "");
  const authToken = useAppStore((s) => s.token);
  // Signed out when the page opened (or signed out here) -> joining happens right after they sign in.
  const [signedOutEarlier, setSignedOutEarlier] = useState(false);
  useEffect(() => {
    // Read the store directly: during hydration the hook still returns the server value (signed out).
    if (!useAppStore.getState().token) setSignedOutEarlier(true);
  }, [authToken]);

  const previewQuery = useQuery({
    queryKey: ["invite-preview", token],
    queryFn: () => fetchPreview(token),
    retry: false,
  });

  if (previewQuery.isLoading) {
    return (
      <Centered>
        <div className="flex items-center gap-2 text-sm text-[var(--text-muted)]">
          <Loader2 className="w-4 h-4 animate-spin" /> Checking your invite…
        </div>
      </Centered>
    );
  }

  const data = previewQuery.data;
  if (previewQuery.isError || !data || "notFound" in data || data.state !== "active") {
    const message = previewQuery.isError
      ? "Could not reach the server. Try again in a moment."
      : data && "notFound" in data
        ? data.notFound
        : (data as InvitePreview | undefined)?.message || "This invite link can no longer be used.";
    return (
      <Centered>
        <div className="flex items-start gap-3">
          <XCircle className="w-5 h-5 text-rose-500 shrink-0 mt-0.5" />
          <div>
            <h1 className="font-semibold mb-1">This invite can&apos;t be used</h1>
            <p className="text-sm text-[var(--text-muted)] mb-4">{message}</p>
            <a href="/" className="text-sm text-blue-600 dark:text-blue-400 hover:underline">
              Go to CrowdCode
            </a>
          </div>
        </div>
      </Centered>
    );
  }

  return (
    <AuthGate aside={<InviteSummary preview={data} />}>
      <JoinStep token={token} preview={data} signedInHere={signedOutEarlier} />
    </AuthGate>
  );
}
