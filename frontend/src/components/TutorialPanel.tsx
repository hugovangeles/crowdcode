"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, ChevronDown, GraduationCap, Loader2, Play, Sparkles, Wand2, X } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export interface TutorialMessage {
  id: string;
  who: string;
  text: string;
  tone: "info" | "success" | "warning";
  step: string;
  at: string;
}

export interface TutorialState {
  id: string;
  project_id: string;
  status: "active" | "completed" | "dismissed";
  step: {
    key: string;
    index: number;
    total: number;
    title: string;
    body: string;
    stage: string;
    kind: "action" | "observe" | "wait";
    prefill: string | null;
    prefill_zh: string;
    goto: { href: string; label: string } | null;
    waiting: string;
    can_auto: boolean;
  };
  steps: Array<{ key: string; title: string; stage: string }>;
  teammates: Record<string, { name: string; role: string; avatar_color: string }>;
  messages: TutorialMessage[];
}

export const TUTORIAL_QUERY_KEY = ["tutorial", "current"];

/** Starts a fresh tutorial and switches the app to its sandbox project. */
export function useStartTutorial() {
  const qc = useQueryClient();
  const router = useRouter();
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const setTutorialMinimized = useAppStore((s) => s.setTutorialMinimized);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");

  async function start() {
    setStarting(true);
    setError("");
    try {
      const t = await apiFetch<TutorialState>("/tutorials", { method: "POST" });
      qc.setQueryData(TUTORIAL_QUERY_KEY, t);
      // Refresh the project list first, so the new sandbox project is known before it becomes active.
      await qc.invalidateQueries();
      setActiveProjectId(t.project_id);
      setTutorialMinimized(false);
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the tutorial");
    } finally {
      setStarting(false);
    }
  }
  return { start, starting, error };
}

function Avatar({ who, tutorial }: { who: string; tutorial: TutorialState }) {
  if (who === "system") {
    return (
      <span className="w-7 h-7 rounded-full bg-blue-600 text-white inline-flex items-center justify-center shrink-0">
        <Bot className="w-4 h-4" />
      </span>
    );
  }
  const mate = tutorial.teammates[who];
  return (
    <span
      className="w-7 h-7 rounded-full text-white text-xs font-bold inline-flex items-center justify-center shrink-0"
      style={{ backgroundColor: mate?.avatar_color || "#64748b" }}
      title={mate ? `${mate.name}：${mate.role}` : who}
    >
      {(mate?.name || who).charAt(0).toUpperCase()}
    </span>
  );
}

const TONE: Record<string, string> = {
  info: "border-[var(--border-subtle)]",
  success: "border-emerald-500/40 bg-emerald-500/5",
  warning: "border-amber-500/40 bg-amber-500/5",
};

export function TutorialPanel() {
  const qc = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  const token = useAppStore((s) => s.token);
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const setTutorialPrefill = useAppStore((s) => s.setTutorialPrefill);
  const setTutorialProjectId = useAppStore((s) => s.setTutorialProjectId);
  const minimized = useAppStore((s) => s.tutorialMinimized);
  const setMinimized = useAppStore((s) => s.setTutorialMinimized);
  const { start, starting } = useStartTutorial();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const feedRef = useRef<HTMLDivElement>(null);
  const lastCount = useRef(0);

  const query = useQuery({
    queryKey: TUTORIAL_QUERY_KEY,
    queryFn: () => apiFetch<TutorialState | null>("/tutorials/current"),
    enabled: !!token,
    refetchInterval: (q) => (q.state.data?.status === "active" ? 2500 : false),
  });
  const t = query.data;

  useEffect(() => {
    setTutorialProjectId(t && t.status !== "dismissed" ? t.project_id : null);
  }, [t, setTutorialProjectId]);

  // Teammates act on the server: when they say something new, refresh every page's data.
  useEffect(() => {
    const n = t?.messages.length || 0;
    if (n !== lastCount.current) {
      const first = lastCount.current === 0;
      if (!first) qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "tutorial" });
      lastCount.current = n;
      requestAnimationFrame(() =>
        feedRef.current?.scrollTo({ top: feedRef.current.scrollHeight, behavior: first ? "auto" : "smooth" })
      );
    }
  }, [t?.messages.length, qc]);

  if (!t || t.status === "dismissed") return null;

  async function act(action: "next" | "auto") {
    if (!t) return;
    setBusy(true);
    setError("");
    try {
      const next = await apiFetch<TutorialState>(`/tutorials/${t.id}/actions`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      qc.setQueryData(TUTORIAL_QUERY_KEY, next);
      qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "tutorial" });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  async function dismiss() {
    if (!t) return;
    await apiFetch(`/tutorials/${t.id}/dismiss`, { method: "POST" });
    qc.setQueryData(TUTORIAL_QUERY_KEY, null);
  }

  function prefill() {
    if (!t?.step.prefill) return;
    setTutorialPrefill(t.step.prefill);
    if (pathname !== "/prompts") router.push("/prompts");
  }

  const step = t.step;
  const wrongProject = activeProjectId !== t.project_id;
  const progress = Math.round((step.index / step.total) * 100);
  const counter = t.status === "completed" ? "Done" : `${step.index + 1}/${step.total}`;

  if (minimized) {
    return (
      <button
        type="button"
        onClick={() => setMinimized(false)}
        className="fixed bottom-4 right-4 z-40 inline-flex items-center gap-2 px-4 py-2.5 rounded-full bg-blue-600 text-white text-sm font-semibold shadow-xl hover:bg-blue-700"
      >
        <GraduationCap className="w-4 h-4" />
        Tutorial {counter}: {step.title}
      </button>
    );
  }

  return (
    <aside
      aria-label="Tutorial"
      className="fixed bottom-4 right-4 z-40 w-[min(400px,calc(100vw-2rem))] max-h-[min(720px,calc(100vh-5rem))] cc-card shadow-2xl flex flex-col overflow-hidden"
    >
      {/* Header */}
      <div className="px-4 pt-3 pb-2 border-b border-[var(--border-subtle)] bg-gradient-to-br from-blue-500/10 to-violet-500/10">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-blue-700 dark:text-blue-300">
            <GraduationCap className="w-4 h-4" />
            Tutorial · {counter}
            {step.stage && (
              <span className="px-1.5 py-0.5 rounded bg-blue-600 text-white text-[10px] font-bold">{step.stage}</span>
            )}
          </div>
          <button
            type="button"
            onClick={() => setMinimized(true)}
            className="p-1 rounded hover:bg-[var(--bg-muted)] text-[var(--text-muted)]"
            title="Minimize"
          >
            <ChevronDown className="w-4 h-4" />
          </button>
        </div>
        <div className="mt-2 h-1 rounded-full bg-[var(--bg-muted)] overflow-hidden">
          <div className="h-full bg-blue-600 transition-all" style={{ width: `${progress}%` }} />
        </div>
      </div>

      {/* Current step */}
      <div className="px-4 py-3 space-y-2.5 border-b border-[var(--border-subtle)]">
        <h2 className="text-sm font-bold">{step.title}</h2>
        {wrongProject && (
          <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-2 text-xs flex items-center justify-between gap-2">
            <span>You are in another project. The tutorial runs in its own Tutorial project.</span>
            <button
              type="button"
              onClick={() => setActiveProjectId(t.project_id)}
              className="shrink-0 px-2 py-1 rounded bg-amber-600 text-white font-semibold"
            >
              Back to tutorial
            </button>
          </div>
        )}
        <p className="text-xs leading-relaxed whitespace-pre-line text-[var(--text-primary)]">{step.body}</p>

        {step.prefill && (
          <div className="rounded-md border border-[var(--border-subtle)] bg-[var(--bg-muted)] p-2.5 space-y-1.5">
            <div className="font-mono text-[11px] leading-snug">{step.prefill}</div>
            {step.prefill_zh && <div className="text-[11px] text-[var(--text-muted)]">{step.prefill_zh}</div>}
            <button
              type="button"
              onClick={prefill}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold"
            >
              <Sparkles className="w-3.5 h-3.5" />
              Fill the prompt box
            </button>
            <div className="text-[10px] text-[var(--text-muted)]">Use this exact wording: without an LLM key the local rules match keywords.</div>
          </div>
        )}

        {step.waiting && (
          <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
            {step.waiting}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2 pt-0.5">
          {step.goto && (
            <Link
              href={step.goto.href}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-[var(--border-subtle)] hover:bg-[var(--bg-muted)] text-xs font-semibold"
            >
              {step.goto.label} →
            </Link>
          )}
          {t.status === "active" && step.kind === "observe" && (
            <button
              type="button"
              disabled={busy}
              onClick={() => act("next")}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold disabled:opacity-60"
            >
              <Play className="w-3.5 h-3.5" />
              {step.key === "welcome" ? "Start" : "Continue"}
            </button>
          )}
          {t.status === "active" && step.kind !== "observe" && step.can_auto && (
            <button
              type="button"
              disabled={busy}
              onClick={() => act("auto")}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-muted)] disabled:opacity-60"
            >
              <Wand2 className="w-3.5 h-3.5" />
              Do it for me
            </button>
          )}
          {t.status === "completed" && (
            <button
              type="button"
              disabled={starting}
              onClick={start}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold disabled:opacity-60"
            >
              <Play className="w-3.5 h-3.5" />
              Start again
            </button>
          )}
          {busy && <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--text-muted)]" />}
        </div>
        {error && <div className="text-xs text-rose-600 dark:text-rose-400">{error}</div>}
      </div>

      {/* Teammate feed */}
      <div ref={feedRef} className="flex-1 min-h-[120px] overflow-y-auto px-4 py-3 space-y-2.5">
        {t.messages.map((m) => (
          <div key={m.id} className="flex items-start gap-2">
            <Avatar who={m.who} tutorial={t} />
            <div className={`min-w-0 flex-1 rounded-lg border px-2.5 py-1.5 ${TONE[m.tone] || TONE.info}`}>
              <div className="text-[10px] font-semibold text-[var(--text-muted)]">
                {m.who === "system" ? "CrowdCode" : t.teammates[m.who]?.name || m.who}
              </div>
              <div className="text-xs leading-relaxed">{m.text}</div>
            </div>
          </div>
        ))}
      </div>

      <div className="px-4 py-2 border-t border-[var(--border-subtle)] flex items-center justify-between text-[11px] text-[var(--text-muted)]">
        <span>Teammates are simulated and react to what you do</span>
        <button type="button" onClick={dismiss} className="inline-flex items-center gap-1 hover:text-rose-600">
          <X className="w-3 h-3" />
          End tutorial
        </button>
      </div>
    </aside>
  );
}

/** Card on the Overview page that starts (or resumes) the tutorial with one click. */
export function TutorialStartCard() {
  const { start, starting, error } = useStartTutorial();
  const token = useAppStore((s) => s.token);
  const setActiveProjectId = useAppStore((s) => s.setActiveProjectId);
  const setMinimized = useAppStore((s) => s.setTutorialMinimized);
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const current = useQuery({
    queryKey: TUTORIAL_QUERY_KEY,
    queryFn: () => apiFetch<TutorialState | null>("/tutorials/current"),
    enabled: !!token,
  });
  const running = current.data && current.data.status === "active" ? current.data : null;
  if (running && running.project_id === activeProjectId) return null;

  return (
    <section className="cc-card p-5 flex flex-wrap items-center justify-between gap-4 border-blue-500/30 bg-gradient-to-r from-blue-500/5 to-violet-500/5">
      <div className="flex items-start gap-3 min-w-0">
        <span className="w-10 h-10 rounded-xl bg-blue-600 text-white inline-flex items-center justify-center shrink-0">
          <GraduationCap className="w-5 h-5" />
        </span>
        <div className="min-w-0">
          <h2 className="text-base font-bold">New here? Take the interactive tutorial (about 10 minutes)</h2>
          <p className="text-sm text-[var(--text-muted)] max-w-2xl">
            CrowdCode sets up a sandbox project where simulated teammates Jimmy, Bear and Olivia edit one HTML page with
            you. You&rsquo;ll hit L0, L1, L2 and L5 conflicts and see how CrowdCode catches problems before code is
            written. No LLM key needed.
          </p>
          {error && <p className="text-sm text-rose-600 dark:text-rose-400 mt-1">{error}</p>}
        </div>
      </div>
      {running ? (
        <button
          type="button"
          onClick={() => {
            setActiveProjectId(running.project_id);
            setMinimized(false);
          }}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold"
        >
          <Play className="w-4 h-4" />
          Resume tutorial
        </button>
      ) : (
        <button
          type="button"
          disabled={starting}
          onClick={start}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold disabled:opacity-60"
        >
          {starting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
          Start tutorial
        </button>
      )}
    </section>
  );
}
