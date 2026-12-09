"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Link2, Trash2, UserPlus } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";
import { PROJECT_ROLES, ROLE_INFO, roleLabel } from "@/lib/roles";

interface Member {
  id: string;
  username: string;
  full_name: string;
  email: string;
  roles: string[];
}

interface Invite {
  id: string;
  label: string;
  roles: string[];
  token_hint: string;
  expires_at: string | null;
  max_uses: number | null;
  use_count: number;
  revoked_at: string | null;
  created_at: string | null;
  created_by: { username: string; full_name: string } | null;
  state: "active" | "revoked" | "expired" | "used_up";
  token?: string;
}

const EXPIRY_OPTIONS = [
  { value: "1", label: "1 day" },
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "never", label: "Never" },
];

const USES_OPTIONS = [
  { value: "", label: "Unlimited" },
  { value: "1", label: "1 person" },
  { value: "5", label: "5 people" },
  { value: "25", label: "25 people" },
];

const STATE_BADGE: Record<Invite["state"], { text: string; cls: string }> = {
  active: { text: "Active", cls: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400" },
  expired: { text: "Expired", cls: "bg-slate-500/10 text-[var(--text-muted)]" },
  used_up: { text: "Used up", cls: "bg-slate-500/10 text-[var(--text-muted)]" },
  revoked: { text: "Turned off", cls: "bg-slate-500/10 text-[var(--text-muted)]" },
};

function inviteUrl(token: string) {
  return `${window.location.origin}/invite/${token}`;
}

function RoleCheckboxes({
  value,
  onChange,
  disabled,
}: {
  value: string[];
  onChange: (roles: string[]) => void;
  disabled?: boolean;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
      {PROJECT_ROLES.map((r) => (
        <label key={r} className="inline-flex items-center gap-1.5 text-xs" title={ROLE_INFO[r].help}>
          <input
            type="checkbox"
            disabled={disabled}
            checked={value.includes(r)}
            onChange={() => onChange(value.includes(r) ? value.filter((x) => x !== r) : [...value, r])}
          />
          {roleLabel(r)}
        </label>
      ))}
    </div>
  );
}

function sameRoles(a: string[], b: string[]) {
  return a.length === b.length && a.every((r) => b.includes(r));
}

function MemberRow({
  member,
  projectId,
  canManage,
  isYou,
  onChanged,
}: {
  member: Member;
  projectId: string;
  canManage: boolean;
  isYou: boolean;
  onChanged: () => void;
}) {
  const [draft, setDraft] = useState<string[]>(member.roles);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dirty = !sameRoles(draft, member.roles);

  async function save() {
    setBusy(true);
    setError("");
    try {
      await apiFetch(`/projects/${projectId}/members/${member.id}`, {
        method: "PUT",
        body: JSON.stringify({ roles: draft }),
      });
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not update roles");
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    const who = isYou ? "yourself" : member.full_name;
    if (!window.confirm(`Remove ${who} from this project? They will lose access right away.`)) return;
    setBusy(true);
    setError("");
    try {
      await apiFetch(`/projects/${projectId}/members/${member.id}`, { method: "DELETE" });
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove member");
      setBusy(false);
    }
  }

  return (
    <tr>
      <td className="font-medium">
        {member.full_name}
        {isYou && <span className="ml-1.5 text-[10px] font-normal text-[var(--text-muted)]">(you)</span>}
        <div className="text-xs font-mono font-normal text-[var(--text-muted)]">@{member.username}</div>
      </td>
      <td className="text-xs text-[var(--text-muted)]">{member.email}</td>
      <td className="text-xs">
        {canManage ? (
          <div className="space-y-1.5">
            <RoleCheckboxes value={draft} onChange={setDraft} disabled={busy} />
            {draft.length === 0 && <p className="text-[11px] text-amber-600">Pick at least one role.</p>}
            {error && <p className="text-[11px] text-rose-600 dark:text-rose-400">{error}</p>}
          </div>
        ) : (
          member.roles.map(roleLabel).join(", ")
        )}
      </td>
      {canManage && (
        <td className="text-right whitespace-nowrap">
          {dirty && (
            <>
              <button
                type="button"
                onClick={() => {
                  setDraft(member.roles);
                  setError("");
                }}
                className="px-2 py-1 text-xs text-[var(--text-muted)] hover:underline"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={busy || draft.length === 0}
                onClick={save}
                className="ml-1 px-3 py-1 rounded-md bg-blue-600 text-white text-xs font-semibold disabled:opacity-60"
              >
                Save
              </button>
            </>
          )}
          {!dirty && (
            <button
              type="button"
              disabled={busy}
              onClick={remove}
              title="Remove from project"
              aria-label={`Remove ${member.full_name} from project`}
              className="p-1.5 rounded-md text-[var(--text-muted)] hover:text-rose-600 hover:bg-rose-500/10"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          )}
        </td>
      )}
    </tr>
  );
}

function InviteLinks({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const [roles, setRoles] = useState<string[]>(["developer"]);
  const [expiry, setExpiry] = useState("7");
  const [maxUses, setMaxUses] = useState("");
  const [created, setCreated] = useState<Invite | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const invitesQuery = useQuery({
    queryKey: ["project-invites", projectId],
    queryFn: () => apiFetch<Invite[]>(`/projects/${projectId}/invites`),
  });

  async function createLink(e: React.FormEvent) {
    e.preventDefault();
    if (roles.length === 0) return;
    setBusy(true);
    setError("");
    setCopied(false);
    try {
      const inv = await apiFetch<Invite>(`/projects/${projectId}/invites`, {
        method: "POST",
        body: JSON.stringify({
          roles,
          expires_in_days: expiry === "never" ? null : Number(expiry),
          max_uses: maxUses ? Number(maxUses) : null,
        }),
      });
      setCreated(inv);
      qc.invalidateQueries({ queryKey: ["project-invites", projectId] });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the link");
    } finally {
      setBusy(false);
    }
  }

  async function copy(token: string) {
    try {
      await navigator.clipboard.writeText(inviteUrl(token));
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  async function revoke(inv: Invite) {
    if (!window.confirm("Turn off this invite link? Anyone who has it will no longer be able to join with it.")) return;
    try {
      await apiFetch(`/projects/${projectId}/invites/${inv.id}`, { method: "DELETE" });
      if (created?.id === inv.id) setCreated(null);
      qc.invalidateQueries({ queryKey: ["project-invites", projectId] });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not turn off the link");
    }
  }

  const invites = invitesQuery.data || [];

  return (
    <div className="cc-card p-5 space-y-4">
      <div>
        <h2 className="text-sm font-semibold flex items-center gap-2">
          <Link2 className="w-4 h-4 text-blue-500" /> Invite link
        </h2>
        <p className="text-xs text-[var(--text-muted)] mt-1">
          Create a link and send it to your teammate however you like. When they open it and sign in or create an
          account, they join this project with the roles you pick here.
        </p>
      </div>

      <form onSubmit={createLink} className="space-y-3">
        <div>
          <div className="text-xs font-medium mb-1.5">Roles for people who join</div>
          <RoleCheckboxes value={roles} onChange={setRoles} />
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-xs">
            <span className="block font-medium mb-1">Expires after</span>
            <select className="cc-input py-1.5" value={expiry} onChange={(e) => setExpiry(e.target.value)}>
              {EXPIRY_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs">
            <span className="block font-medium mb-1">Can be used by</span>
            <select className="cc-input py-1.5" value={maxUses} onChange={(e) => setMaxUses(e.target.value)}>
              {USES_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <button
            type="submit"
            disabled={busy || roles.length === 0}
            className="px-4 py-2 rounded-lg bg-blue-600 text-white text-xs font-semibold disabled:opacity-60"
          >
            {busy ? "Creating…" : "Create invite link"}
          </button>
        </div>
        {roles.length === 0 && <p className="text-[11px] text-amber-600">Pick at least one role.</p>}
        {error && <p className="text-xs text-rose-600 dark:text-rose-400">{error}</p>}
      </form>

      {created?.token && (
        <div className="p-3 rounded-lg border border-blue-500/30 bg-blue-500/5 space-y-2">
          <div className="flex items-center gap-2">
            <input
              readOnly
              className="cc-input font-mono text-xs flex-1"
              value={inviteUrl(created.token)}
              onFocus={(e) => e.currentTarget.select()}
              aria-label="Invite link"
            />
            <button
              type="button"
              onClick={() => copy(created.token!)}
              className="px-3 py-2 rounded-lg bg-blue-600 text-white text-xs font-semibold inline-flex items-center gap-1.5"
            >
              {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
          <p className="text-[11px] text-[var(--text-muted)]">
            Copy the link now. For security, the full link is shown only once; you can always create a new one.
          </p>
        </div>
      )}

      {invites.length > 0 && (
        <div className="cc-table-wrap">
          <table className="cc-table">
            <thead>
              <tr>
                <th scope="col">Link</th>
                <th scope="col">Roles</th>
                <th scope="col">Expires</th>
                <th scope="col">Used</th>
                <th scope="col">Status</th>
                <th scope="col" />
              </tr>
            </thead>
            <tbody>
              {invites.map((inv) => (
                <tr key={inv.id}>
                  <td className="text-xs">
                    <span className="font-mono">…/invite/{inv.token_hint}…</span>
                    <div className="text-[11px] text-[var(--text-muted)]">
                      by {inv.created_by?.full_name || "unknown"}
                      {inv.created_at ? `, ${new Date(inv.created_at).toLocaleDateString()}` : ""}
                    </div>
                  </td>
                  <td className="text-xs">{inv.roles.map(roleLabel).join(", ")}</td>
                  <td className="text-xs">{inv.expires_at ? new Date(inv.expires_at).toLocaleString() : "Never"}</td>
                  <td className="text-xs">
                    {inv.use_count}
                    {inv.max_uses ? ` / ${inv.max_uses}` : ""}
                  </td>
                  <td>
                    <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${STATE_BADGE[inv.state].cls}`}>
                      {STATE_BADGE[inv.state].text}
                    </span>
                  </td>
                  <td className="text-right">
                    {inv.state === "active" && (
                      <button
                        type="button"
                        onClick={() => revoke(inv)}
                        className="text-xs text-rose-600 dark:text-rose-400 hover:underline"
                      >
                        Turn off
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function AddExistingAccount({ projectId, onChanged }: { projectId: string; onChanged: () => void }) {
  const [identifier, setIdentifier] = useState("");
  const [roles, setRoles] = useState<string[]>(["developer"]);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (roles.length === 0) return;
    setMsg(null);
    try {
      await apiFetch(`/projects/${projectId}/members`, {
        method: "POST",
        body: JSON.stringify({ email_or_username: identifier, roles }),
      });
      setMsg({ ok: true, text: `${identifier.trim()} now has access to this project.` });
      setIdentifier("");
      onChanged();
    } catch (err) {
      setMsg({ ok: false, text: err instanceof Error ? err.message : "Could not add this person" });
    }
  }

  return (
    <div className="cc-card p-5 space-y-3">
      <div>
        <h2 className="text-sm font-semibold flex items-center gap-2">
          <UserPlus className="w-4 h-4 text-blue-500" /> Add someone who already has an account
        </h2>
        <p className="text-xs text-[var(--text-muted)] mt-1">
          Enter their CrowdCode username or email. If they don&apos;t have an account yet, send them an invite link
          instead.
        </p>
      </div>
      <form onSubmit={add} className="space-y-3">
        <input
          className="cc-input"
          required
          placeholder="Username or email"
          value={identifier}
          onChange={(e) => setIdentifier(e.target.value)}
        />
        <RoleCheckboxes value={roles} onChange={setRoles} />
        <div className="flex items-center justify-between gap-3">
          <span
            className={`text-xs ${msg?.ok === false ? "text-rose-600 dark:text-rose-400" : "text-[var(--text-muted)]"}`}
          >
            {msg?.text}
          </span>
          <button
            type="submit"
            disabled={roles.length === 0 || !identifier.trim()}
            className="px-4 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-semibold disabled:opacity-60 shrink-0"
          >
            Add to project
          </button>
        </div>
      </form>
    </div>
  );
}

export default function TeamPage() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const me = useAppStore((s) => s.user);

  const projectQuery = useQuery({
    queryKey: ["project-detail", activeProjectId],
    queryFn: () => apiFetch<Record<string, any>>(`/projects/${activeProjectId}`),
    enabled: !!activeProjectId,
  });

  const yourRoles: string[] = projectQuery.data?.your_roles || [];
  const canManage = yourRoles.includes("project_admin") || yourRoles.includes("organization_owner");
  const members: Member[] = projectQuery.data?.members || [];
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["project-detail", activeProjectId] });
    qc.invalidateQueries({ queryKey: ["projects"] });
  };

  return (
    <AuthGate>
      <AppShell description="Who can work on this project and what each person may do. A person can hold several roles.">
        <div className="space-y-6">

          {activeProjectId && canManage && (
            <div className="grid xl:grid-cols-[3fr_2fr] gap-6 items-start">
              <InviteLinks projectId={activeProjectId} />
              <AddExistingAccount projectId={activeProjectId} onChanged={refresh} />
            </div>
          )}

          <div className="cc-card p-5 space-y-3">
            <div className="flex items-baseline justify-between gap-3">
              <h2 className="text-sm font-semibold">Members ({members.length})</h2>
              {!canManage && projectQuery.data && (
                <span className="text-xs text-[var(--text-muted)]">Only project admins can change roles.</span>
              )}
            </div>
            <div className="cc-table-wrap">
              <table className="cc-table">
                <thead>
                  <tr>
                    <th scope="col">Member</th>
                    <th scope="col">Email</th>
                    <th scope="col">Roles</th>
                    {canManage && <th scope="col" />}
                  </tr>
                </thead>
                <tbody>
                  {members.map((m) => (
                    <MemberRow
                      key={`${m.id}:${m.roles.join(",")}`}
                      member={m}
                      projectId={activeProjectId!}
                      canManage={canManage}
                      isYou={m.id === me?.id}
                      onChanged={refresh}
                    />
                  ))}
                </tbody>
              </table>
            </div>
            <dl className="grid sm:grid-cols-2 gap-x-6 gap-y-1 pt-2 text-[11px] text-[var(--text-muted)]">
              {PROJECT_ROLES.map((r) => (
                <div key={r}>
                  <dt className="inline font-medium">{roleLabel(r)}:</dt> <dd className="inline">{ROLE_INFO[r].help}</dd>
                </div>
              ))}
            </dl>
          </div>
        </div>
      </AppShell>
    </AuthGate>
  );
}
