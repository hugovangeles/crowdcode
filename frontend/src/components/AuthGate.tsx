"use client";

import { useState } from "react";
import { GitMerge, ShieldCheck, Sparkles, Users } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { AuthUser, useAppStore } from "@/lib/store";

interface AuthResponse {
  access_token: string;
  user: AuthUser;
}

const DEMO_USERS = [
  { username: "ben", label: "Ben Chen", role: "Org Owner / PO", color: "#2563eb" },
  { username: "jimmy", label: "Jimmy Lin", role: "Developer", color: "#0d9488" },
  { username: "bear", label: "Bear Wang", role: "Product Owner / Dev", color: "#d97706" },
  { username: "observer", label: "Olivia Guest", role: "Observer", color: "#64748b" },
];

export function AuthGate({ children }: { children: React.ReactNode }) {
  const token = useAppStore((s) => s.token);
  const setAuth = useAppStore((s) => s.setAuth);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [usernameOrEmail, setUsernameOrEmail] = useState("ben");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("crowdcode-demo-password");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  if (token) return <>{children}</>;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const res =
        mode === "login"
          ? await apiFetch<AuthResponse>("/auth/login", {
              method: "POST",
              body: JSON.stringify({ username_or_email: usernameOrEmail, password }),
            })
          : await apiFetch<AuthResponse>("/auth/register", {
              method: "POST",
              body: JSON.stringify({
                email,
                username: usernameOrEmail,
                full_name: fullName,
                password,
              }),
            });
      setAuth(res.access_token, res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
    }
  }

  async function quickLogin(username: string) {
    setError("");
    setLoading(true);
    try {
      const res = await apiFetch<AuthResponse>("/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username_or_email: username,
          password: "crowdcode-demo-password",
        }),
      });
      setAuth(res.access_token, res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Quick sign-in failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center p-6">
      <div className="w-full max-w-4xl grid md:grid-cols-2 gap-6">
        <div className="cc-card p-6 flex flex-col justify-between">
          <div>
            <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-md bg-blue-500/10 text-blue-600 dark:text-blue-400 text-xs font-semibold mb-4">
              <Sparkles className="w-3.5 h-3.5" />
              Intent-First Engineering Governance
            </div>
            <h1 className="text-2xl font-bold tracking-tight mb-2">CrowdCode</h1>
            <p className="text-sm text-[var(--text-muted)] mb-6">
              Humans decide what the system should become. AI detects semantic conflicts before
              code is written, facilitates team consensus, and dispatches the Central Coding Agent.
            </p>
            <div className="space-y-3 text-sm">
              <div className="flex items-start gap-2.5">
                <Users className="w-4 h-4 text-blue-500 mt-0.5 shrink-0" />
                <span>Multi-human natural-language Intent Gateway with semantic conflict grouping</span>
              </div>
              <div className="flex items-start gap-2.5">
                <ShieldCheck className="w-4 h-4 text-emerald-500 mt-0.5 shrink-0" />
                <span>Role-based consensus, immutable Decision Records, and 4-layer Project State</span>
              </div>
              <div className="flex items-start gap-2.5">
                <GitMerge className="w-4 h-4 text-amber-500 mt-0.5 shrink-0" />
                <span>Single-Writer Central Agent, isolated Git branches, pytest gates & PR merge</span>
              </div>
            </div>
          </div>

          <div className="mt-6 pt-5 border-t border-[var(--border-subtle)]">
            <p className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)] mb-2.5">
              Demo Team Quick Sign-In (Seeded Accounts)
            </p>
            <div className="grid grid-cols-2 gap-2">
              {DEMO_USERS.map((u) => (
                <button
                  key={u.username}
                  type="button"
                  disabled={loading}
                  onClick={() => quickLogin(u.username)}
                  className="flex items-center gap-2 p-2 rounded-lg border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-left transition"
                >
                  <span
                    className="w-7 h-7 rounded-full flex items-center justify-center text-white text-xs font-bold shrink-0"
                    style={{ backgroundColor: u.color }}
                  >
                    {u.label[0]}
                  </span>
                  <div className="min-w-0">
                    <div className="text-xs font-semibold truncate">{u.label}</div>
                    <div className="text-[11px] text-[var(--text-muted)] truncate">{u.role}</div>
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="cc-card p-6">
          <div className="flex gap-2 mb-5 border-b border-[var(--border-subtle)] pb-3">
            <button
              type="button"
              onClick={() => setMode("login")}
              className={`px-3 py-1.5 rounded-md text-sm font-medium ${
                mode === "login"
                  ? "bg-blue-600 text-white"
                  : "text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => setMode("register")}
              className={`px-3 py-1.5 rounded-md text-sm font-medium ${
                mode === "register"
                  ? "bg-blue-600 text-white"
                  : "text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
              }`}
            >
              Create Account
            </button>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === "register" && (
              <>
                <div>
                  <label className="block text-xs font-medium mb-1">Full Name</label>
                  <input
                    className="cc-input"
                    required
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="Alex Rivera"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium mb-1">Email</label>
                  <input
                    type="email"
                    className="cc-input"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="alex@company.com"
                  />
                </div>
              </>
            )}
            <div>
              <label className="block text-xs font-medium mb-1">
                {mode === "login" ? "Username or Email" : "Username"}
              </label>
              <input
                className="cc-input"
                required
                value={usernameOrEmail}
                onChange={(e) => setUsernameOrEmail(e.target.value)}
                placeholder="ben"
              />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Password</label>
              <input
                type="password"
                className="cc-input"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
            {error && (
              <div className="p-2.5 rounded-md bg-rose-500/10 border border-rose-500/30 text-rose-600 dark:text-rose-400 text-xs">
                {error}
              </div>
            )}
            <button
              type="submit"
              disabled={loading}
              className="w-full py-2 px-4 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold disabled:opacity-60 transition"
            >
              {loading ? "Authenticating..." : mode === "login" ? "Sign In to CrowdCode" : "Register & Create Workspace"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
