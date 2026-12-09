"use client";

import { useState } from "react";
import { FolderGit2, GitMerge, ShieldCheck, Users } from "lucide-react";
import { ApiError, apiFetch } from "@/lib/api";
import { AuthUser, useAppStore } from "@/lib/store";

interface AuthResponse {
  access_token: string;
  user: AuthUser;
}

const FEATURES = [
  {
    icon: Users,
    tint: "bg-blue-500/10 text-blue-600 dark:text-blue-400",
    title: "Catch conflicts before they cost you",
    body: "Overlapping or contradictory requests are flagged the moment they are submitted, not at merge time.",
  },
  {
    icon: ShieldCheck,
    tint: "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400",
    title: "Clear decisions, clear ownership",
    body: "Every change is approved by the right people and recorded with who decided and why.",
  },
  {
    icon: GitMerge,
    tint: "bg-amber-500/10 text-amber-600 dark:text-amber-400",
    title: "Delivered safely, every time",
    body: "Approved work is built on an isolated branch and must pass your tests before it reaches main.",
  },
];

// Same limits as the backend's RegisterRequest schema.
const PASSWORD_MIN = 6;
const PASSWORD_MAX = 128;
const USERNAME_MIN = 2;
const USERNAME_MAX = 60;
const FULL_NAME_MAX = 120;

type FieldErrors = Record<string, string>;

function validate(
  mode: "login" | "register",
  v: { usernameOrEmail: string; email: string; fullName: string; password: string }
): FieldErrors {
  const errs: FieldErrors = {};
  if (mode === "login") {
    if (!v.usernameOrEmail.trim()) errs.username_or_email = "Enter your username or email.";
    if (!v.password) errs.password = "Enter your password.";
    return errs;
  }
  if (!v.fullName.trim()) errs.full_name = "Full name is required.";
  else if (v.fullName.length > FULL_NAME_MAX) errs.full_name = `Full name must be at most ${FULL_NAME_MAX} characters.`;
  if (!v.email.trim()) errs.email = "Email is required.";
  else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v.email.trim()))
    errs.email = "Email is not a valid address (expected something like name@company.com).";
  const u = v.usernameOrEmail.trim();
  if (!u) errs.username = "Username is required.";
  else if (u.length < USERNAME_MIN)
    errs.username = `Username must be at least ${USERNAME_MIN} characters (you entered ${u.length}).`;
  else if (u.length > USERNAME_MAX) errs.username = `Username must be at most ${USERNAME_MAX} characters.`;
  if (!v.password) errs.password = "Password is required.";
  else if (v.password.length < PASSWORD_MIN)
    errs.password = `Password must be at least ${PASSWORD_MIN} characters (you entered ${v.password.length}).`;
  else if (v.password.length > PASSWORD_MAX) errs.password = `Password must be at most ${PASSWORD_MAX} characters.`;
  return errs;
}

function FieldError({ message }: { message?: string }) {
  if (!message) return null;
  return <p className="mt-1 text-xs text-rose-600 dark:text-rose-400">{message}</p>;
}

export function AuthGate({
  children,
  aside,
}: {
  children: React.ReactNode;
  /** Replaces the product pitch on the left, e.g. with what an invite link is for. */
  aside?: React.ReactNode;
}) {
  const token = useAppStore((s) => s.token);
  const setAuth = useAppStore((s) => s.setAuth);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [usernameOrEmail, setUsernameOrEmail] = useState("");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [loading, setLoading] = useState(false);

  if (token) return <>{children}</>;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    const local = validate(mode, { usernameOrEmail, email, fullName, password });
    setFieldErrors(local);
    if (Object.keys(local).length) {
      setError("Please fix the highlighted fields.");
      return;
    }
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
      if (err instanceof ApiError && mode === "login" && err.status === 401) {
        setError("Incorrect username/email or password.");
      } else if (err instanceof ApiError) {
        setFieldErrors(err.fieldErrors);
        setError(err.message);
      } else {
        setError(err instanceof Error ? `Could not reach the server: ${err.message}` : "Authentication failed");
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center p-6">
      <div className="w-full max-w-4xl grid md:grid-cols-2 gap-6">
        <div className="cc-card p-6 flex flex-col justify-between">
          {aside ?? (
          <div>
            <div className="flex items-center gap-2 mb-6">
              <FolderGit2 className="w-5 h-5 text-blue-600 dark:text-blue-400" />
              <span className="font-bold tracking-tight">CrowdCode</span>
            </div>
            <h1 className="text-2xl md:text-3xl font-bold tracking-tight leading-tight mb-3">
              Build together.
              <br />
              Ship without collisions.
            </h1>
            <p className="text-sm text-[var(--text-muted)] mb-7 leading-relaxed">
              Your whole team describes changes in plain language. CrowdCode spots conflicting requests
              before any code is written, gets the right people to agree, and has an AI agent deliver the
              change, tested and ready to merge.
            </p>
            <ul className="space-y-4 text-sm">
              {FEATURES.map(({ icon: Icon, tint, title, body }) => (
                <li key={title} className="flex items-start gap-3">
                  <span className={`w-8 h-8 rounded-lg inline-flex items-center justify-center shrink-0 ${tint}`}>
                    <Icon className="w-4 h-4" />
                  </span>
                  <div>
                    <div className="font-semibold">{title}</div>
                    <div className="text-[var(--text-muted)] leading-relaxed">{body}</div>
                  </div>
                </li>
              ))}
            </ul>
          </div>
          )}
        </div>

        <div className="cc-card p-6">
          <div className="flex gap-2 mb-5 border-b border-[var(--border-subtle)] pb-3">
            <button
              type="button"
              onClick={() => {
                setMode("login");
                setError("");
                setFieldErrors({});
              }}
              className={`px-3 py-1.5 rounded-md text-sm font-medium ${
                mode === "login"
                  ? "bg-blue-600 text-white"
                  : "text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
              }`}
            >
              Sign in
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("register");
                setError("");
                setFieldErrors({});
              }}
              className={`px-3 py-1.5 rounded-md text-sm font-medium ${
                mode === "register"
                  ? "bg-blue-600 text-white"
                  : "text-[var(--text-muted)] hover:bg-[var(--bg-muted)]"
              }`}
            >
              Create account
            </button>
          </div>

          <form onSubmit={handleSubmit} noValidate className="space-y-4">
            {mode === "register" && (
              <>
                <div>
                  <label className="block text-xs font-medium mb-1">Full name</label>
                  <input
                    className="cc-input"
                    required
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="Alex Rivera"
                    aria-invalid={!!fieldErrors.full_name}
                  />
                  <FieldError message={fieldErrors.full_name} />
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
                    aria-invalid={!!fieldErrors.email}
                  />
                  <FieldError message={fieldErrors.email} />
                </div>
              </>
            )}
            <div>
              <label className="block text-xs font-medium mb-1">
                {mode === "login" ? "Username or email" : "Username"}
              </label>
              <input
                className="cc-input"
                required
                value={usernameOrEmail}
                onChange={(e) => setUsernameOrEmail(e.target.value)}
                placeholder={mode === "login" ? "you@company.com" : "alex"}
                aria-invalid={!!(fieldErrors.username_or_email || fieldErrors.username)}
              />
              {mode === "register" && !fieldErrors.username && (
                <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                  {USERNAME_MIN}–{USERNAME_MAX} characters.
                </p>
              )}
              <FieldError message={fieldErrors.username_or_email || fieldErrors.username} />
            </div>
            <div>
              <label className="block text-xs font-medium mb-1">Password</label>
              <input
                type="password"
                className="cc-input"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-invalid={!!fieldErrors.password}
              />
              {mode === "register" && !fieldErrors.password && (
                <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                  At least {PASSWORD_MIN} characters.
                </p>
              )}
              <FieldError message={fieldErrors.password} />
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
              {loading ? mode === "login" ? "Signing in..." : "Creating account..." : mode === "login" ? "Sign in" : "Create account"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
