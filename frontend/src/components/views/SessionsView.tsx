"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bot,
  Brain,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleDot,
  FileCode2,
  FilePen,
  FileSearch,
  FolderTree,
  GitBranch,
  GitMerge,
  Info,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  Search,
  Send,
  ShieldAlert,
  Square,
  TestTube2,
  Undo2,
  Globe,
  Trash2,
  Users,
  X,
  PanelRightClose,
  PanelRightOpen,
  Paperclip,
  X as XIcon,
  FileText,
} from "lucide-react";
import { StatusBadge } from "@/components/StatusBadge";
import { API_BASE, apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

type Block = Record<string, any>;
type Msg = { id: string; seq: number; role: "user" | "assistant" | "event"; blocks: Block[]; meta: Record<string, any> };
type Alert = {
  key: string;
  kind: string;
  severity: "high" | "medium" | "low" | "info";
  stage: string;
  title: string;
  detail: string;
  path?: string;
  conflict_id?: string | null;
  action?: string;
};
type Attachment = { name: string; mime: string; data_url: string; size: number };

const MAX_ATTACH = 10;

function readAsDataUrl(f: File): Promise<string> {
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(String(r.result));
    r.onerror = () => rej(r.error);
    r.readAsDataURL(f);
  });
}

/** Thumbnails for images, a chip for other files; optional remove button. */
function AttachmentChips({ files, onRemove, dark }: { files: Attachment[]; onRemove?: (i: number) => void; dark?: boolean }) {
  if (!files.length) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {files.map((f, i) => (
        <div key={i} className="relative group">
          {f.mime.startsWith("image/") ? (
            <a href={f.data_url} target="_blank" rel="noreferrer">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={f.data_url} alt={f.name} title={f.name} className="h-16 w-16 object-cover rounded-md border border-[var(--border-subtle)]" />
            </a>
          ) : (
            <div
              title={f.name}
              className={`h-16 max-w-[180px] px-2 rounded-md border flex items-center gap-1.5 text-xs ${dark ? "border-white/30 bg-white/10" : "border-[var(--border-subtle)] bg-[var(--bg-muted)]"}`}
            >
              <FileText className="w-4 h-4 shrink-0" />
              <span className="truncate">{f.name}</span>
            </div>
          )}
          {onRemove && (
            <button
              type="button"
              aria-label={`Remove ${f.name}`}
              onClick={() => onRemove(i)}
              className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full bg-black/70 text-white flex items-center justify-center"
            >
              <XIcon className="w-3 h-3" />
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

/** Attachments stored in a user message (image/document blocks with base64, or inlined text files). */
function messageAttachments(blocks: any[]): Attachment[] {
  const out: Attachment[] = [];
  for (const b of blocks) {
    if ((b.type === "image" || b.type === "document") && b.source?.data) {
      out.push({ name: b._name || "file", mime: b.source.media_type, data_url: `data:${b.source.media_type};base64,${b.source.data}`, size: 0 });
    } else if (b.type === "text" && b._attachment) {
      const body = String(b.text).replace(/^<attached_file[^>]*>\n?/, "").replace(/\n?<\/attached_file>$/, "");
      out.push({ name: b._attachment, mime: "text/plain", data_url: `data:text/plain;charset=utf-8,${encodeURIComponent(body)}`, size: 0 });
    }
  }
  return out;
}

type SessionData = Record<string, any> & {
  id: string;
  title: string;
  status: string;
  alerts: Alert[];
  messages?: Msg[];
  files?: Array<{ path: string; status: string; diff: string; added: number; removed: number }>;
};

/** What the live stream has produced since the last saved state, rendered after the saved transcript. */
type LiveItem =
  | { kind: "user"; text: string; files?: Attachment[] }
  | { kind: "text"; text: string }
  | { kind: "thinking"; text: string }
  | { kind: "tool"; id: string; name: string; input?: Record<string, any>; result?: Record<string, any> }
  | { kind: "event"; event: Block }
  | { kind: "status"; text: string }
  | { kind: "error"; text: string };

const TOOL_ICON: Record<string, typeof FileCode2> = {
  list_files: FolderTree,
  grep: Search,
  read_file: FileSearch,
  write_file: FilePen,
  edit_file: FilePen,
  delete_file: Trash2,
  fetch_url: Globe,
  run_checks: TestTube2,
};

const SEV: Record<string, string> = {
  high: "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300",
  medium: "border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-300",
  low: "border-sky-500/40 bg-sky-500/10 text-sky-800 dark:text-sky-300",
  info: "border-slate-500/30 bg-slate-500/10 text-[var(--text-secondary)]",
};

// ---------------------------------------------------------------------------
// Small rendering helpers
// ---------------------------------------------------------------------------

function RichText({ text }: { text: string }) {
  // Fenced code blocks, inline code and **bold**; everything else as pre-wrapped text.
  const parts = text.split(/(```[\s\S]*?```)/g);
  return (
    <div className="text-sm leading-relaxed space-y-2">
      {parts.map((p, i) => {
        if (p.startsWith("```")) {
          const lang = (p.match(/^```([^\n]*)/)?.[1] || "").trim();
          const body = p.replace(/^```[^\n]*\n?/, "").replace(/```$/, "");
          const lines = body.split("\n").filter((l) => l.trim()).length;
          // Code stays folded: people read the summary, and open the code only when they want it.
          return (
            <details key={i} className="rounded-md border border-[var(--border-subtle)] text-xs">
              <summary className="cursor-pointer select-none px-2.5 py-1.5 text-[var(--text-muted)] hover:bg-[var(--bg-muted)]">
                Code{lang ? ` (${lang})` : ""} · {lines} line{lines === 1 ? "" : "s"}
              </summary>
              <pre className="cc-muted p-2.5 overflow-x-auto font-mono">{body}</pre>
            </details>
          );
        }
        if (!p.trim()) return null;
        const inline = p.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/g);
        return (
          <p key={i} className="whitespace-pre-wrap">
            {inline.map((s, j) =>
              s.startsWith("`") && s.endsWith("`") && s.length > 1 ? (
                <code key={j} className="cc-muted rounded px-1 py-0.5 text-[0.8em] font-mono">
                  {s.slice(1, -1)}
                </code>
              ) : s.startsWith("**") && s.endsWith("**") ? (
                <strong key={j}>{s.slice(2, -2)}</strong>
              ) : (
                <span key={j}>{s}</span>
              )
            )}
          </p>
        );
      })}
    </div>
  );
}

function DiffView({ diff }: { diff: string }) {
  if (!diff) return <div className="text-xs text-[var(--text-muted)]">No textual change.</div>;
  return (
    <pre className="text-[11px] leading-[1.45] font-mono overflow-x-auto rounded-md border border-[var(--border-subtle)] max-h-96">
      {diff.split("\n").map((line, i) => {
        const cls = line.startsWith("+++") || line.startsWith("---")
          ? "text-[var(--text-muted)]"
          : line.startsWith("+")
            ? "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300"
            : line.startsWith("-")
              ? "bg-rose-500/15 text-rose-800 dark:text-rose-300"
              : line.startsWith("@@")
                ? "text-sky-600 dark:text-sky-400"
                : "";
        return (
          <div key={i} className={`px-2 ${cls}`}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}

function toolSummary(name: string, input?: Record<string, any>) {
  if (!input) return "";
  if (name === "grep") return `/${input.pattern || ""}/${input.glob ? ` in ${input.glob}` : ""}`;
  if (name === "list_files") return input.pattern || "all files";
  if (name === "fetch_url") return `${input.url || ""}${input.mode === "html" ? " (html)" : ""}`;
  if (name === "read_file") return `${input.path}${input.start_line ? `:${input.start_line}-${input.end_line || ""}` : ""}`;
  return input.path || "";
}

function ToolCard({ name, input, result, running }: { name: string; input?: Record<string, any>; result?: Record<string, any>; running?: boolean }) {
  const [open, setOpen] = useState(false); // tool details (diffs, file contents) are folded until clicked
  const Icon = TOOL_ICON[name] || FileCode2;
  const blocked = result?.blocked;
  const err = result?.is_error;
  const status = running && !result ? (
    <Loader2 className="w-3.5 h-3.5 animate-spin text-blue-500" />
  ) : blocked ? (
    <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-rose-600"><Lock className="w-3 h-3" />Blocked by Claim Guard</span>
  ) : err ? (
    <span className="text-[11px] font-semibold text-rose-600">error</span>
  ) : (
    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" />
  );
  const content = typeof result?.content === "string" ? result.content : "";
  return (
    <div className={`rounded-md border ${blocked ? "border-rose-500/50" : "border-[var(--border-subtle)]"} text-xs`}>
      <button type="button" onClick={() => setOpen(!open)} className="w-full flex items-center gap-2 px-2.5 py-1.5 hover:bg-[var(--bg-muted)] text-left">
        {open ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
        <Icon className="w-3.5 h-3.5 text-[var(--text-muted)]" />
        <span className="font-mono font-semibold">{name}</span>
        <span className="font-mono text-[var(--text-muted)] truncate flex-1">{toolSummary(name, input)}</span>
        {result?.diff && (
          <span className="font-mono text-[11px]">
            <span className="text-emerald-600">+{(result.diff.match(/^\+(?!\+\+)/gm) || []).length}</span>{" "}
            <span className="text-rose-600">-{(result.diff.match(/^-(?!--)/gm) || []).length}</span>
          </span>
        )}
        {status}
      </button>
      {(result?.guard || []).length > 0 && !blocked && (
        <div className="mx-2.5 mb-1.5 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-800 dark:text-amber-300 flex gap-1.5">
          <ShieldAlert className="w-3.5 h-3.5 shrink-0 mt-px" />
          <div>{(result?.guard || []).join(" ")}</div>
        </div>
      )}
      {open && (
        <div className="px-2.5 pb-2.5 space-y-2">
          {result?.diff ? <DiffView diff={result.diff} /> : null}
          {!result?.diff && content && (
            <pre className={`cc-muted rounded p-2 font-mono text-[11px] max-h-72 overflow-auto whitespace-pre-wrap ${blocked ? "text-rose-700 dark:text-rose-300" : ""}`}>
              {content}
            </pre>
          )}
          {name === "write_file" && input?.content && !result && (
            <pre className="cc-muted rounded p-2 font-mono text-[11px] max-h-40 overflow-auto">{input.content}</pre>
          )}
        </div>
      )}
    </div>
  );
}

function Thinking({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  if (!text.trim()) return null;
  return (
    <div className="text-xs text-[var(--text-muted)]">
      <button type="button" onClick={() => setOpen(!open)} className="inline-flex items-center gap-1 hover:text-[var(--text-secondary)]">
        <Brain className="w-3 h-3" /> Thinking {open ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
      </button>
      {open && <div className="mt-1 pl-4 border-l border-[var(--border-subtle)] whitespace-pre-wrap italic">{text}</div>}
    </div>
  );
}

function EventCard({ ev }: { ev: Block }) {
  if (ev.type === "alert") {
    return (
      <div className={`rounded-md border px-3 py-2 text-xs flex gap-2 ${SEV[ev.severity] || SEV.info}`}>
        <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
        <div className="min-w-0">
          <div className="font-semibold">
            <span className="font-mono text-[10px] mr-1.5 opacity-80">{ev.stage}</span>
            {ev.title}
          </div>
          <div className="mt-0.5">{ev.detail}</div>
          {ev.conflict_id && (
            <Link href={`/conflicts/${ev.conflict_id}`} className="underline font-medium">
              Open the conflict
            </Link>
          )}
        </div>
      </div>
    );
  }
  if (ev.type === "intent") {
    return (
      <div className="rounded-md border border-[var(--border-subtle)] px-3 py-2 text-xs flex flex-wrap items-center gap-2">
        <CircleDot className="w-3.5 h-3.5 text-blue-500" />
        <span>Intent registered (L1 + L2 checks ran):</span>
        <span className="font-semibold">{ev.title}</span>
        <StatusBadge value={ev.status} />
        {ev.relationship && <span className="text-[var(--text-muted)]">relationship: {ev.relationship}</span>}
        {ev.resource_conflicts > 0 && <span className="text-amber-600">{ev.resource_conflicts} footprint overlap(s)</span>}
        {ev.conflict_id && (
          <Link href={`/conflicts/${ev.conflict_id}`} className="underline text-rose-600">
            conflict
          </Link>
        )}
      </div>
    );
  }
  if (ev.type === "l0_hint") {
    return (
      <div className={`rounded-md border px-3 py-2 text-xs flex gap-2 ${SEV.medium}`}>
        <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
        <div>
          <span className="font-mono text-[10px] mr-1.5">L0</span>
          {ev.message}
        </div>
      </div>
    );
  }
  if (ev.type === "handoff") {
    return (
      <div className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-300 flex gap-2">
        <GitMerge className="w-3.5 h-3.5 shrink-0 mt-0.5" />
        <div>
          {ev.auto && ev.next === "queued"
            ? "Merging into main automatically: tests and the merge gate run on these exact changes first."
            : ev.next === "queued"
            ? `Handed off: ${ev.decision_code} is queued. Validation, review and the merge gate run on these exact changes.`
            : "Handed off: waiting for a product owner to approve the intent (Overview → Requests). It will then run with these changes."}
        </div>
      </div>
    );
  }
  if (ev.type === "error") {
    return <div className={`rounded-md border px-3 py-2 text-xs ${SEV.high}`}>{ev.message}</div>;
  }
  if (ev.type === "merged") {
    return (
      <div className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-800 dark:text-emerald-300 flex gap-2">
        <CheckCircle2 className="w-3.5 h-3.5 shrink-0 mt-0.5" />
        <div>{ev.text}</div>
      </div>
    );
  }
  return (
    <div className="text-xs text-[var(--text-muted)] flex items-center gap-1.5">
      <Info className="w-3 h-3" /> {ev.text || ev.message || JSON.stringify(ev)}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Working indicator: stays visible while a turn runs
// ---------------------------------------------------------------------------

function phaseOf(live: LiveItem[], liveResults: Set<string>): string {
  const last = live[live.length - 1];
  if (!last || last.kind === "user") return "Thinking";
  if (last.kind === "thinking") return "Reasoning";
  if (last.kind === "text") return "Writing";
  if (last.kind === "tool") return liveResults.has(last.id) ? "Thinking" : `Running ${last.name.replace(/_/g, " ")}`;
  if (last.kind === "status") return last.text.replace(/[.…]+$/, "");
  return "Working";
}

function WorkingIndicator({ phase }: { phase: string }) {
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    const t0 = Date.now();
    const id = setInterval(() => setSecs(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(id);
  }, []);
  return (
    <div className="flex items-center gap-2 text-xs text-[var(--text-muted)] py-1" role="status" aria-live="polite">
      <span className="inline-flex gap-1">
        {[0, 150, 300].map((d) => (
          <span key={d} className="w-1.5 h-1.5 rounded-full bg-blue-500 animate-bounce" style={{ animationDelay: `${d}ms` }} />
        ))}
      </span>
      <span className="bg-gradient-to-r from-[var(--text-muted)] via-blue-400 to-[var(--text-muted)] bg-[length:200%_100%] bg-clip-text text-transparent animate-[cc-shimmer_2s_linear_infinite]">
        {phase}…
      </span>
      <span className="tabular-nums opacity-70">{secs}s</span>
      <style>{`@keyframes cc-shimmer { from { background-position: 200% 0 } to { background-position: -200% 0 } }`}</style>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Transcript
// ---------------------------------------------------------------------------

function Transcript({ messages, live, running }: { messages: Msg[]; live: LiveItem[]; running: boolean }) {
  const results = useMemo(() => {
    const map: Record<string, Block> = {};
    for (const m of messages) for (const b of m.blocks) if (b.type === "tool_result") map[b.tool_use_id] = b;
    return map;
  }, [messages]);
  const liveResults = useMemo(() => {
    const ids = new Set<string>();
    for (const it of live) if (it.kind === "tool" && it.result) ids.add(it.id);
    return ids;
  }, [live]);

  return (
    <div className="space-y-3">
      {messages.map((m) => {
        if (m.role === "event") return <EventCard key={m.id} ev={m.blocks[0] || {}} />;
        if (m.role === "user") {
          const texts = m.blocks.filter((b) => b.type === "text" && !b._attachment && !String(b.text).startsWith("[CrowdCode notice]"));
          const files = messageAttachments(m.blocks);
          if (!texts.length && !files.length) return null;
          return (
            <div key={m.id} className="flex flex-col items-end gap-1.5">
              <AttachmentChips files={files} />
              {texts.length > 0 && (
                <div className="max-w-[85%] rounded-lg bg-blue-600 text-white px-3 py-2 text-sm whitespace-pre-wrap">{texts.map((b) => b.text).join("\n")}</div>
              )}
            </div>
          );
        }
        return (
          <div key={m.id} className="space-y-2">
            {m.blocks.map((b, i) =>
              b.type === "thinking" ? (
                <Thinking key={i} text={b.thinking || ""} />
              ) : b.type === "text" ? (
                <RichText key={i} text={b.text || ""} />
              ) : b.type === "tool_use" ? (
                <ToolCard key={b.id} name={b.name} input={b.input} result={results[b.id]} />
              ) : null
            )}
          </div>
        );
      })}
      {live.map((it, i) => {
        if (it.kind === "user")
          return (
            <div key={`l${i}`} className="flex flex-col items-end gap-1.5">
              <AttachmentChips files={it.files || []} />
              {it.text && <div className="max-w-[85%] rounded-lg bg-blue-600 text-white px-3 py-2 text-sm whitespace-pre-wrap">{it.text}</div>}
            </div>
          );
        if (it.kind === "text") return <RichText key={`l${i}`} text={it.text} />;
        if (it.kind === "thinking") return <Thinking key={`l${i}`} text={it.text} />;
        if (it.kind === "tool") return <ToolCard key={`l${i}`} name={it.name} input={it.input} result={it.result} running={running && !liveResults.has(it.id)} />;
        if (it.kind === "event") return <EventCard key={`l${i}`} ev={it.event} />;
        if (it.kind === "error") return <EventCard key={`l${i}`} ev={{ type: "error", message: it.text }} />;
        if (running && i === live.length - 1) return null; // the working indicator shows it
        return (
          <div key={`l${i}`} className="text-xs text-[var(--text-muted)] flex items-center gap-1.5">
            <Loader2 className={`w-3 h-3 ${running ? "animate-spin" : "hidden"}`} /> {it.text}
          </div>
        );
      })}
      {running && <WorkingIndicator phase={phaseOf(live, liveResults)} />}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main view
// ---------------------------------------------------------------------------

export default function SessionsView() {
  const qc = useQueryClient();
  const projectId = useAppStore((s) => s.activeProjectId);
  const token = useAppStore((s) => s.token);
  const me = useAppStore((s) => s.user);
  const tutorialPrefill = useAppStore((s) => s.tutorialPrefill);
  const setTutorialPrefill = useAppStore((s) => s.setTutorialPrefill);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [live, setLive] = useState<LiveItem[]>([]);
  const [running, setRunning] = useState(false);
  const [frozen, setFrozen] = useState<Msg[] | null>(null);
  const [hints, setHints] = useState<Array<{ kind: string; message: string }>>([]);
  const [notice, setNotice] = useState("");
  const [openFile, setOpenFile] = useState<string | null>(null);
  const [showChanges, setShowChanges] = useState(false);
  const [showClaims, setShowClaims] = useState(false);
  const [pickModel, setPickModel] = useState("");
  useEffect(() => {
    const sid = new URLSearchParams(window.location.search).get("session");
    if (sid) setActiveId(sid);
  }, []);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const list = useQuery({
    queryKey: ["sessions", projectId],
    queryFn: () => apiFetch<{ mine: SessionData[]; others: SessionData[] }>(`/projects/${projectId}/sessions`),
    enabled: !!projectId,
  });
  const session = useQuery({
    queryKey: ["session", activeId],
    queryFn: () => apiFetch<SessionData>(`/sessions/${activeId}`),
    enabled: !!activeId,
    // A turn still running on the server (page reloaded, second tab): poll until it finishes.
    refetchInterval: (q) => {
      const d = q.state.data as any;
      if (d?.busy && !running) return 2000;
      if (d?.status === "handed_off" && d?.auto_merge) return 3000; // merging: the session reopens by itself
      return false;
    },
  });
  // Right-hand panel (conflicts, changes, claim board): one click to hide, remembered per browser.
  const [panelOpen, setPanelOpen] = useState(true);
  useEffect(() => {
    if (localStorage.getItem("cc-session-panel") === "closed") setPanelOpen(false);
  }, []);
  function togglePanel() {
    setPanelOpen((o) => {
      localStorage.setItem("cc-session-panel", o ? "closed" : "open");
      return !o;
    });
  }
  const claims = useQuery({
    queryKey: ["claims", projectId],
    queryFn: () => apiFetch<{ claims: Array<Record<string, any>> }>(`/projects/${projectId}/claims`),
    enabled: !!projectId,
  });

  // Pick the most recent session of mine when the page opens (once: "New session" must not snap back to it).
  const autoPicked = useRef(false);
  useEffect(() => {
    if (autoPicked.current || !list.data) return;
    autoPicked.current = true;
    if (!activeId && list.data.mine?.length) setActiveId(list.data.mine[0].id);
  }, [list.data, activeId]);
  useEffect(() => {
    setActiveId(null);
    autoPicked.current = false;
  }, [projectId]);

  // Switching sessions drops what was on screen for the previous one.
  useEffect(() => {
    if (running) return;
    setLive([]);
    setFrozen(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId]);

  const [creating, setCreating] = useState(false);
  async function newSession() {
    if (!projectId || creating || running) return;
    setCreating(true);
    try {
      const created = await apiFetch<SessionData>(`/projects/${projectId}/sessions`, { method: "POST", body: JSON.stringify({ model_ref: pickModel }) });
      autoPicked.current = true;
      qc.setQueryData(["session", created.id], created);
      setLive([]);
      setFrozen(null);
      setHints([]);
      setNotice("");
      setActiveId(created.id);
      qc.invalidateQueries({ queryKey: ["sessions", projectId] });
      setTimeout(() => inputRef.current?.focus(), 30);
    } catch (e: any) {
      setNotice(e?.message || "Could not start a new session.");
    } finally {
      setCreating(false);
    }
  }

  // The tutorial panel hands over a ready-made prompt: start a fresh session with it.
  useEffect(() => {
    if (!tutorialPrefill) return;
    setActiveId(null);
    setDraft(tutorialPrefill);
    setTutorialPrefill(null);
    setTimeout(() => {
      inputRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
      inputRef.current?.focus();
    }, 50);
  }, [tutorialPrefill, setTutorialPrefill]);

  // L0 while typing: approved decisions and the project rule only, never other people's intents.
  useEffect(() => {
    if (!projectId || draft.trim().length < 12) {
      setHints([]);
      return;
    }
    const h = setTimeout(async () => {
      try {
        const res = await apiFetch<{ hints: Array<{ kind: string; message: string }> }>(`/projects/${projectId}/intents/precheck`, {
          method: "POST",
          body: JSON.stringify({ draft }),
        });
        setHints(res.hints || []);
      } catch {
        setHints([]);
      }
    }, 800);
    return () => clearTimeout(h);
  }, [draft, projectId]);

  // The chat box has a fixed height (the rest of the window) and scrolls by itself; the page does not grow.
  const chatRef = useRef<HTMLElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);
  const [chatTop, setChatTop] = useState(0);
  useEffect(() => {
    const measure = () => {
      if (chatRef.current) setChatTop(chatRef.current.getBoundingClientRect().top + window.scrollY);
    };
    measure();
    // Re-measure whenever anything above the chat changes height (banners, header text, late-loading data).
    const ro = new ResizeObserver(measure);
    ro.observe(document.body);
    window.addEventListener("resize", measure);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, []);
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickToBottom.current) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [live, session.data?.messages?.length, activeId]);

  const models = useQuery({
    queryKey: ["session-models", projectId],
    queryFn: () =>
      apiFetch<{ models: Array<{ ref: string; provider: string; model: string; source: string }>; opencode_default: string; errors: string[]; default_model?: { ref: string; label: string; source: string } }>(
        `/projects/${projectId}/session-models`,
      ),
    enabled: !!projectId,
    staleTime: 5 * 60_000,
  });
  const data = session.data;
  const readonly = !!data?.readonly;
  const merging = data?.status === "handed_off" && !!data?.auto_merge; // auto-merge in flight: reopens by itself
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  async function addFiles(list: FileList | File[]) {
    const picked = Array.from(list).slice(0, Math.max(0, MAX_ATTACH - attachments.length));
    const added: Attachment[] = [];
    for (const f of picked) {
      const isMedia = f.type.startsWith("image/") || f.type === "application/pdf";
      if (f.size > (isMedia ? 8 : 0.4) * 1024 * 1024) {
        setNotice(`${f.name} is too large (images and PDFs up to 8 MB, text files up to 400 KB).`);
        continue;
      }
      const name = f.name || (f.type.startsWith("image/") ? `pasted-image.${f.type.split("/")[1] || "png"}` : "file");
      added.push({ name, mime: f.type || "text/plain", data_url: await readAsDataUrl(f), size: f.size });
    }
    if (added.length) setAttachments((a) => [...a, ...added].slice(0, MAX_ATTACH));
  }
  const remoteBusy = !running && !!(data as any)?.busy; // started before this page loaded
  const wasRemoteBusy = useRef(false);
  useEffect(() => {
    if (wasRemoteBusy.current && !remoteBusy) {
      qc.invalidateQueries({ queryKey: ["sessions", projectId] });
      qc.invalidateQueries({ queryKey: ["claims", projectId] });
    }
    wasRemoteBusy.current = remoteBusy;
  }, [remoteBusy, qc, projectId]);
  const messages = frozen ?? data?.messages ?? [];
  const canChat = !readonly && (!data || data.status === "active");

  const currentModel = activeId && data && data.status === "active" && !readonly ? data.model_ref || "" : pickModel;
  async function chooseModel(ref: string) {
    setPickModel(ref);
    if (activeId && data && data.status === "active" && !readonly) {
      const updated = await apiFetch<SessionData>(`/sessions/${activeId}`, { method: "PATCH", body: JSON.stringify({ model_ref: ref }) });
      qc.setQueryData(["session", activeId], (old: SessionData | undefined) => (old ? { ...old, model_ref: updated.model_ref } : old));
    }
  }

  async function send(override?: string) {
    const text = (override ?? draft).trim();
    const files = override === undefined ? attachments : [];
    if ((!text && !files.length) || running || remoteBusy || !projectId) return;
    if (merging) {
      setNotice("Merging the last change into main; this session reopens in a moment, then send again.");
      return;
    }
    let sid = activeId;
    setNotice("");
    if (!sid || data?.status !== "active" || readonly) {
      const created = await apiFetch<SessionData>(`/projects/${projectId}/sessions`, { method: "POST", body: JSON.stringify({ model_ref: pickModel }) });
      sid = created.id;
      setActiveId(sid);
      qc.setQueryData(["session", sid], created);
      setFrozen(created.messages || []);
    } else {
      setFrozen(data?.messages || []);
    }
    setDraft("");
    if (files.length) setAttachments([]);
    setHints([]);
    setLive([{ kind: "user", text, files }]);
    stickToBottom.current = true;
    setRunning(true);
    let sawDone = false;
    try {
      const resp = await fetch(`${API_BASE}/sessions/${sid}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ content: text, attachments: files.map(({ name, mime, data_url }) => ({ name, mime, data_url })) }),
      });
      if (!resp.ok || !resp.body) {
        let detail = `HTTP ${resp.status}`;
        try {
          detail = (await resp.json()).detail || detail;
        } catch {}
        setLive((l) => [...l, { kind: "error", text: detail }]);
        sawDone = true; // nothing ran; keep the error on screen
        return;
      }
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          if (!chunk.startsWith("data: ")) continue;
          const ev = JSON.parse(chunk.slice(6));
          if (ev.type === "done") sawDone = true;
          handleEvent(ev);
        }
      }
    } catch (e) {
      setLive((l) => [...l, { kind: "error", text: e instanceof Error ? e.message : "Connection lost" }]);
    } finally {
      setRunning(false);
      await qc.invalidateQueries({ queryKey: ["session", sid] });
      qc.invalidateQueries({ queryKey: ["sessions", projectId] });
      qc.invalidateQueries({ queryKey: ["claims", projectId] });
      qc.invalidateQueries({ queryKey: ["intents"] });
      if (sawDone) {
        setFrozen(null);
        setLive([]);
      } else {
        // The stream broke before the turn finished (server restart, network): say so instead of going quiet.
        setLive((l) =>
          l.some((it) => it.kind === "error")
            ? l
            : [...l, { kind: "error", text: "Lost the connection to the agent before it finished. Send your message again." }]
        );
      }
    }
  }

  function handleEvent(ev: Record<string, any>) {
    setLive((items) => {
      const l = [...items];
      const last = l[l.length - 1];
      switch (ev.type) {
        case "text":
          if (last?.kind === "text") l[l.length - 1] = { ...last, text: last.text + ev.delta };
          else l.push({ kind: "text", text: ev.delta });
          break;
        case "thinking":
          if (last?.kind === "thinking") l[l.length - 1] = { ...last, text: last.text + ev.delta };
          else l.push({ kind: "thinking", text: ev.delta });
          break;
        case "tool_call_start":
          l.push({ kind: "tool", id: ev.id, name: ev.name });
          break;
        case "tool_call": {
          const i = l.findIndex((x) => x.kind === "tool" && x.id === ev.id);
          if (i >= 0) l[i] = { ...(l[i] as any), input: ev.input };
          else l.push({ kind: "tool", id: ev.id, name: ev.name, input: ev.input });
          break;
        }
        case "tool_result": {
          const i = l.findIndex((x) => x.kind === "tool" && x.id === ev.id);
          if (i >= 0) l[i] = { ...(l[i] as any), result: ev };
          break;
        }
        case "event":
          l.push({ kind: "event", event: ev.event });
          break;
        case "alert":
          l.push({ kind: "event", event: { type: "alert", ...ev.alert } });
          break;
        case "status":
          l.push({ kind: "status", text: ev.text });
          break;
        case "agent":
          if (ev.offline) l.push({ kind: "event", event: { type: "info", text: `Offline agent (no model connected): ${ev.reason}` } });
          break;
        case "error":
          l.push({ kind: "error", text: ev.message });
          break;
      }
      return l.filter((x, i) => x.kind !== "status" || i === l.length - 1);
    });
    if (ev.type === "files" || ev.type === "alert") {
      qc.invalidateQueries({ queryKey: ["claims", projectId] });
    }
  }

  async function act(path: string, body?: unknown) {
    if (!activeId) return;
    setNotice("");
    try {
      const res = await apiFetch<any>(`/sessions/${activeId}/${path}`, { method: "POST", body: body ? JSON.stringify(body) : undefined });
      if (res?.result?.status === "conflict") setNotice(`Sync stopped: ${res.result.files.join(", ")} changed on both sides. Connect a model so the agent can redo your change on the new version.`);
      if (res?.result?.status === "needs_agent") setNotice("");
      if (res?.result?.status === "rebased") setNotice("Synced: your change re-applied cleanly on the latest main.");
      if (path === "undo") {
        setFrozen(null);
        if (res?.result?.text) setDraft(res.result.text);
        setNotice(res?.result?.text ? "Undid the last turn. Your message is back in the box if you want to send it differently." : "Undid the sync.");
      }
      if (res?.result?.next === "awaiting_approval") setNotice("Handed off. A product owner approves the intent next; the pipeline will use these exact changes.");
      if (res?.result?.next === "queued") setNotice(`Handed off: ${res.result.decision_code} is in the execution queue.`);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "Action failed");
    }
    qc.invalidateQueries({ queryKey: ["session", activeId] });
    qc.invalidateQueries({ queryKey: ["sessions", projectId] });
    qc.invalidateQueries({ queryKey: ["claims", projectId] });
  }

  const lastBlockedPath = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--)
      for (const b of messages[i].blocks) if (b.type === "tool_result" && b.blocked && b.path) return b.path as string;
    return null;
  }, [messages]);

  const alerts: Alert[] = data?.alerts || [];
  const claimRows = claims.data?.claims || [];
  const byPath = useMemo(() => {
    const m: Record<string, Array<Record<string, any>>> = {};
    for (const c of claimRows) (m[c.path] ||= []).push(c);
    return m;
  }, [claimRows]);

  return (
    <div
      style={{ ["--chat-h" as any]: chatTop ? `calc(100vh - ${Math.round(chatTop) + 24}px)` : "calc(100vh - 140px)" }}
      className={`grid gap-4 lg:grid-cols-[200px_minmax(0,1fr)] ${panelOpen ? "xl:grid-cols-[220px_minmax(0,1fr)_300px]" : "xl:grid-cols-[220px_minmax(0,1fr)_44px]"}`}>
      {/* Session list */}
      <aside className="space-y-3 lg:h-[var(--chat-h)] lg:overflow-y-auto lg:pr-1">
        <button
          type="button"
          onClick={newSession}
          disabled={creating || running || !projectId}
          className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold disabled:opacity-60"
        >
          {creating ? <Loader2 className="w-4 h-4 animate-spin" /> : <Plus className="w-4 h-4" />} New session
        </button>
        <div className="cc-card p-2 space-y-1">
          <div className="px-1.5 pt-1 text-[11px] font-semibold uppercase tracking-wide text-[var(--text-muted)]">My sessions</div>
          {(list.data?.mine || []).length === 0 && <div className="px-1.5 py-2 text-xs text-[var(--text-muted)]">None yet.</div>}
          {(list.data?.mine || []).map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => setActiveId(s.id)}
              className={`w-full text-left rounded-md px-2 py-1.5 text-xs hover:bg-[var(--bg-muted)] ${s.id === activeId ? "bg-[var(--bg-muted)] ring-1 ring-blue-500/40" : ""}`}
            >
              <div className="flex items-center gap-1.5">
                {s.busy ? <Loader2 className="w-3 h-3 animate-spin text-blue-500" /> : <Bot className="w-3 h-3 text-[var(--text-muted)]" />}
                <span className="font-medium truncate flex-1">{s.title}</span>
                {s.alerts?.some((a: Alert) => a.severity === "high") ? (
                  <span className="w-2 h-2 rounded-full bg-rose-500" title="Conflict alert" />
                ) : s.alerts?.some((a: Alert) => a.severity === "medium") ? (
                  <span className="w-2 h-2 rounded-full bg-amber-500" title="Heads-up" />
                ) : null}
              </div>
              <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-[var(--text-muted)]">
                {s.status !== "active" ? <span>{s.status.replace("_", " ")}</span> : s.intent ? <span>{s.intent.status}</span> : <span>empty</span>}
                {s.claims?.length > 0 && <span>· {s.claims.length} file(s)</span>}
              </div>
            </button>
          ))}
        </div>
        <div className="cc-card p-2 space-y-1">
          <div className="px-1.5 pt-1 text-[11px] font-semibold uppercase tracking-wide text-[var(--text-muted)] flex items-center gap-1">
            <Users className="w-3 h-3" /> Teammates working now
          </div>
          {(list.data?.others || []).length === 0 && <div className="px-1.5 py-2 text-xs text-[var(--text-muted)]">Nobody else has a live session.</div>}
          {(list.data?.others || []).map((s) => (
            <button key={s.id} type="button" onClick={() => setActiveId(s.id)} className="w-full text-left rounded-md px-2 py-1.5 text-xs hover:bg-[var(--bg-muted)]">
              <div className="flex items-center gap-1.5">
                <span className="w-4 h-4 rounded-full text-[9px] text-white grid place-items-center" style={{ background: s.user?.avatar_color }}>
                  {s.user?.full_name?.[0]}
                </span>
                <span className="truncate flex-1">{s.title}</span>
                {s.busy && <Loader2 className="w-3 h-3 animate-spin text-blue-500" />}
              </div>
              <div className="mt-0.5 text-[10px] text-[var(--text-muted)] truncate">
                {s.user?.full_name} · {(s.claims || []).map((c: any) => c.path).join(", ") || "no edits yet"}
              </div>
            </button>
          ))}
        </div>
      </aside>

      {/* Conversation */}
      <section
        ref={chatRef}
        className={`cc-card flex flex-col min-h-[480px] relative ${dragOver ? "ring-2 ring-blue-500" : ""}`}
        style={{ height: "var(--chat-h)" }}
        onDragOver={(e) => {
          if (Array.from(e.dataTransfer.types).includes("Files")) {
            e.preventDefault();
            setDragOver(true);
          }
        }}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragOver(false);
        }}
        onDrop={(e) => {
          if (e.dataTransfer.files.length) {
            e.preventDefault();
            addFiles(e.dataTransfer.files);
          }
          setDragOver(false);
        }}
      >
        <header className="border-b border-[var(--border-subtle)] px-4 py-3 flex flex-wrap items-center gap-2">
          <Bot className="w-4 h-4 text-blue-500" />
          <h1 className="font-semibold text-sm truncate max-w-[50%]">{activeId && data ? data.title : "New agent session"}</h1>
          {data?.intent && <StatusBadge value={data.intent.status} />}
          {data?.status && data.status !== "active" && <StatusBadge value={data.status === "handed_off" ? (data.auto_merge ? "Merging" : "Awaiting Merge") : "Closed"} />}
          {readonly && <span className="text-[11px] text-[var(--text-muted)]">· {data?.user?.full_name}&apos;s session (read-only: only the claimed files are shared)</span>}
          <div className="ml-auto flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
            {data?.branch_name && (
              <span className="inline-flex items-center gap-1 font-mono">
                <GitBranch className="w-3 h-3" />
                {data.branch_name}
              </span>
            )}
            {!readonly && (
              <select
                className="cc-input !w-auto !py-0.5 !text-[11px] font-mono max-w-[220px]"
                title="Model for this session (applies from the next message)"
                value={currentModel}
                disabled={running}
                onChange={(e) => chooseModel(e.target.value)}
              >
                <option value="">
                  {models.data?.default_model ? `Default: ${models.data.default_model.label} (${models.data.default_model.source})` : "Default model"}
                </option>
                {currentModel && !(models.data?.models || []).some((m) => m.ref === currentModel) && <option value={currentModel}>{currentModel}</option>}
                {models.isSuccess && !models.data.models.length && <option disabled>No models yet: add a key in LLM Provision</option>}
                {Object.entries(
                  (models.data?.models || []).reduce<Record<string, Array<{ ref: string; model: string }>>>((acc, m) => {
                    (acc[`${m.provider} · ${m.source}`] ||= []).push(m);
                    return acc;
                  }, {}),
                ).map(([group, items]) => (
                  <optgroup key={group} label={group}>
                    {items.map((m) => (
                      <option key={m.ref} value={m.ref}>
                        {m.model}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
            )}
            {readonly && data?.last_provider && <span className="font-mono">{data.last_provider === "offline" ? "offline agent" : data.last_provider}</span>}
            {(data?.usage?.cost_usd ?? 0) > 0 && <span>${data!.usage.cost_usd.toFixed(3)}</span>}
          </div>
        </header>

        <div
          ref={scrollRef}
          className="flex-1 min-h-0 overflow-y-auto px-4 py-4"
          onScroll={(e) => {
            const el = e.currentTarget;
            stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80; // reading older messages: do not yank down
          }}
        >
          {!activeId || (!messages.length && !live.length) ? (
            <div className="h-full grid place-items-center text-center py-10">
              <div className="max-w-md space-y-2">
                <Bot className="w-8 h-8 mx-auto text-blue-500" />
                <div className="font-semibold">Talk to the coding agent</div>
                <p className="text-xs text-[var(--text-muted)]">
                  Your first message becomes the session&apos;s intent: CrowdCode checks it against approved decisions, the project rule and
                  everyone else&apos;s work (L0–L2) before any code is written. Then keep chatting: the agent edits files on its own branch,
                  and every edit is checked live against what teammates are changing right now.
                </p>
              </div>
            </div>
          ) : readonly ? (
            <div className="space-y-2 text-sm">
              <p className="text-[var(--text-muted)] text-xs">The conversation stays private. Files this session is changing:</p>
              {(data?.claims || []).map((c: any) => (
                <div key={c.path} className="text-xs font-mono">
                  {c.path} — lines {c.ranges.map((r: number[]) => (r[0] === r[1] ? r[0] : `${r[0]}-${r[1]}`)).join(", ")}
                  {c.symbols?.length ? ` (${c.symbols.join(", ")})` : ""}
                </div>
              ))}
            </div>
          ) : (
            <Transcript messages={messages} live={live} running={running || remoteBusy} />
          )}
          <div ref={bottomRef} />
        </div>

        {/* Composer */}
        <div className="border-t border-[var(--border-subtle)] p-3 space-y-2">
          {hints.length > 0 && (
            <div className={`rounded-md border px-2.5 py-1.5 text-xs ${SEV.medium}`}>
              <div className="font-semibold flex items-center gap-1">
                <AlertTriangle className="w-3 h-3" /> L0 check while you type (decisions and project rule only)
              </div>
              {hints.map((h, i) => (
                <div key={i}>{h.message}</div>
              ))}
            </div>
          )}
          {data?.redo && canChat && !running && (
            <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs space-y-1.5">
              <div className="font-semibold flex items-center gap-1.5">
                <AlertTriangle className="w-3.5 h-3.5 text-amber-500" />
                {data.redo.mode === "redo"
                  ? "Resolving the conflicts did not work: the change is redone on the latest main"
                  : `Main changed the same lines as this session: ${data.redo.files.join(", ")}`}
              </div>
              {(data.redo.upstream || []).map((u: any) => (
                <div key={u.sha} className="text-[var(--text-muted)]">
                  <span className="font-mono">{u.sha.slice(0, 7)}</span> {u.subject}
                  {(u.intents || []).length > 0 && <> · intent {u.intents.map((i: any) => `"${i.title}" (${i.by})`).join(", ")}</>}
                </div>
              ))}
              <div className="text-[var(--text-muted)]">
                {data.redo.mode === "redo" ? (
                  <>The session is back on the latest main with a clean tree. The agent implements this session&apos;s goal again on top of it.</>
                ) : (
                  <>
                    Your session was rebased onto the latest main.
                    {data.redo.auto_resolved ? ` ${data.redo.auto_resolved} mechanical conflict(s) were resolved automatically.` : ""} The
                    agent resolves only the hunks that are left; if that fails, it redoes the change on the new main.
                  </>
                )}{" "}
                If the two goals really contradict, it opens a conflict for the team instead.
                {data.redo.started && remoteBusy && <> The agent is working on it now.</>}
              </div>
              <div className="flex gap-2 pt-0.5">
                {!remoteBusy && (
                  <button type="button" onClick={() => send(data.redo.prompt)} className="px-2.5 py-1 rounded-md bg-amber-600 text-white font-semibold">
                    {data.redo.mode === "redo" ? "Let the agent redo it" : "Let the agent resolve it"}
                  </button>
                )}
                <button type="button" onClick={() => act("undo")} className="px-2.5 py-1 rounded-md border border-[var(--border-subtle)]">
                  Undo the sync
                </button>
              </div>
            </div>
          )}
          {notice && (
            <div className="rounded-md border border-[var(--border-subtle)] px-2.5 py-1.5 text-xs flex items-start gap-2">
              <Info className="w-3.5 h-3.5 mt-px shrink-0" />
              <span className="flex-1">{notice}</span>
              <button type="button" onClick={() => setNotice("")}>
                <X className="w-3 h-3" />
              </button>
            </div>
          )}
          <AttachmentChips files={attachments} onRemove={(i) => setAttachments((a) => a.filter((_, j) => j !== i))} />
          <div className="flex gap-2 items-end">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="hidden"
              accept="image/*,application/pdf,.txt,.md,.csv,.json,.html,.css,.js,.ts,.tsx,.jsx,.py,.yml,.yaml,.xml,.svg,.sql,.sh,.log"
              onChange={(e) => {
                if (e.target.files) addFiles(e.target.files);
                e.target.value = "";
              }}
            />
            <button
              type="button"
              aria-label="Attach images or files"
              title="Attach images or files (you can also paste or drop them)"
              onClick={() => fileInputRef.current?.click()}
              className="p-2 rounded-lg border border-[var(--border-subtle)] text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-muted)]"
            >
              <Paperclip className="w-4 h-4" />
            </button>
            <textarea
              ref={inputRef}
              onPaste={(e) => {
                const files = Array.from(e.clipboardData?.files || []);
                if (files.length) {
                  e.preventDefault();
                  addFiles(files);
                }
              }}
              className="cc-textarea flex-1 resize-none"
              rows={draft.split("\n").length > 2 ? 5 : 2}
              placeholder={
                merging
                  ? "Merging the last change into main… you can keep typing; send once it reopens."
                  : !canChat && activeId
                  ? "This session is no longer active. Type here to start a new session."
                  : activeId && messages.length
                    ? "Reply to the agent… (Enter to send, Shift+Enter for a new line)"
                    : "Describe the change you want (e.g. “Add a contact form with name and email to the site footer”)"
              }
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
                  e.preventDefault();
                  send();
                }
              }}
            />
            {running || remoteBusy ? (
              <button type="button" onClick={() => act("abort")} className="px-3 py-2 rounded-lg border border-[var(--border-subtle)] text-sm inline-flex items-center gap-1.5">
                <Square className="w-3.5 h-3.5" /> Stop
              </button>
            ) : (
              <button
                type="button"
                onClick={() => send()}
                disabled={(!draft.trim() && !attachments.length) || !projectId}
                className="px-3 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-sm font-semibold inline-flex items-center gap-1.5 disabled:opacity-50"
              >
                <Send className="w-3.5 h-3.5" /> Send
              </button>
            )}
          </div>
        </div>
      </section>

      {/* Realtime conflicts, changes and the claim board: one section that collapses to the right */}
      {panelOpen ? (
        <aside className="cc-card p-3 space-y-3 lg:col-span-2 xl:col-span-1 xl:h-[var(--chat-h)] xl:overflow-y-auto">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]">Team live view</span>
            <button
              type="button"
              onClick={togglePanel}
              title="Collapse this panel"
              aria-label="Collapse the team live view"
              className="ml-auto p-1 rounded hover:bg-[var(--bg-muted)] text-[var(--text-muted)]"
            >
              <PanelRightClose className="w-4 h-4" />
            </button>
          </div>
        <div className="rounded-lg border border-[var(--border-subtle)] p-3 space-y-2">
          <div className="flex items-center gap-1.5 text-sm font-semibold">
            <ShieldAlert className="w-4 h-4 text-rose-500" /> Realtime conflicts
            <span className="ml-auto text-[10px] font-normal text-[var(--text-muted)]">live</span>
          </div>
          {!data || readonly ? (
            <div className="text-xs text-[var(--text-muted)]">Open one of your sessions to see its alerts.</div>
          ) : alerts.length === 0 ? (
            <div className="text-xs text-emerald-600 dark:text-emerald-400 flex items-center gap-1.5">
              <CheckCircle2 className="w-3.5 h-3.5" /> No overlap with anyone&apos;s work right now.
            </div>
          ) : (
            alerts.map((a) => (
              <div key={a.key} className={`rounded-md border px-2.5 py-2 text-xs ${SEV[a.severity] || SEV.info}`}>
                <div className="font-semibold">
                  <span className="font-mono text-[10px] mr-1 opacity-80">{a.stage}</span>
                  {a.title}
                </div>
                <div className="mt-0.5">{a.detail}</div>
                <div className="mt-1 flex gap-2">
                  {a.action === "sync" && (
                    <button type="button" onClick={() => act("sync")} className="underline font-medium inline-flex items-center gap-1">
                      <RefreshCw className="w-3 h-3" /> Sync with main
                    </button>
                  )}
                  {a.conflict_id && (
                    <Link href={`/conflicts/${a.conflict_id}`} className="underline font-medium">
                      Open conflict
                    </Link>
                  )}
                </div>
              </div>
            ))
          )}
          {lastBlockedPath && data && !readonly && !(data.overrides || []).includes(lastBlockedPath) && (
            <div className={`rounded-md border px-2.5 py-2 text-xs ${SEV.high}`}>
              Claim Guard held an edit to <span className="font-mono">{lastBlockedPath}</span>.
              <button type="button" onClick={() => act("allow", { path: lastBlockedPath })} className="ml-1 underline font-semibold">
                Allow anyway
              </button>
            </div>
          )}
        </div>

        {data && !readonly && (
          <div className="rounded-lg border border-[var(--border-subtle)] p-3 space-y-2">
            <button type="button" onClick={() => setShowChanges((v) => !v)} className="w-full flex items-center gap-1.5 text-sm font-semibold text-left">
              {showChanges ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
              <FileCode2 className="w-4 h-4 text-blue-500" /> Changes on this branch
              <span className="ml-auto text-[11px] font-normal text-[var(--text-muted)]">
                {(data.files || []).length} file{(data.files || []).length === 1 ? "" : "s"}
              </span>
            </button>
            {showChanges && (
              <>
            {(data.files || []).length === 0 && <div className="text-xs text-[var(--text-muted)]">No file changed yet.</div>}
            {(data.files || []).map((f) => (
              <div key={f.path} className="text-xs">
                <button type="button" onClick={() => setOpenFile(openFile === f.path ? null : f.path)} className="w-full flex items-center gap-1.5 hover:underline">
                  {openFile === f.path ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
                  <span className="font-mono truncate flex-1 text-left">{f.path}</span>
                  <span className="text-emerald-600">+{f.added}</span>
                  <span className="text-rose-600">-{f.removed}</span>
                </button>
                {openFile === f.path && (
                  <div className="mt-1">
                    <DiffView diff={f.diff} />
                  </div>
                )}
              </div>
            ))}
            <div className="flex flex-wrap gap-2 pt-1">
              {data.status === "active" ? (
                <>
                  <button
                    type="button"
                    disabled={!(data.files || []).length || running}
                    onClick={() => act("handoff")}
                    className="px-2.5 py-1.5 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold inline-flex items-center gap-1 disabled:opacity-50"
                    title="Validation, AI review, PR and merge gate run on these exact changes"
                  >
                    <GitMerge className="w-3.5 h-3.5" /> {data.auto_merge ? "Merge now" : "Hand off to merge"}
                  </button>
                  <button type="button" disabled={running} onClick={() => act("sync")} className="px-2.5 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs inline-flex items-center gap-1">
                    <RefreshCw className="w-3.5 h-3.5" /> Sync with main
                  </button>
                  <button
                    type="button"
                    disabled={running || !data.can_undo}
                    onClick={() => act("undo")}
                    title="Restore the files to before the last turn (or the last sync)"
                    className="px-2.5 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs inline-flex items-center gap-1 disabled:opacity-50"
                  >
                    <Undo2 className="w-3.5 h-3.5" /> Undo
                  </button>
                  <button type="button" disabled={running} onClick={() => act("close")} className="px-2.5 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs">
                    Close
                  </button>
                </>
              ) : data.status === "handed_off" && data.auto_merge ? (
                <span className="text-xs text-[var(--text-muted)] inline-flex items-center gap-1.5">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" /> Merging into main: tests and merge gate running…
                </span>
              ) : data.status === "handed_off" ? (
                <>
                  <Link href="/execution" className="px-2.5 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs">
                    Execution queue
                  </Link>
                  <button type="button" onClick={() => act("reopen")} className="px-2.5 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs">
                    Reopen to keep editing
                  </button>
                </>
              ) : (
                <button type="button" onClick={() => act("reopen")} className="px-2.5 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs">
                  Reopen
                </button>
              )}
            </div>
              </>
            )}
          </div>
        )}

        <div className="rounded-lg border border-[var(--border-subtle)] p-3 space-y-2">
          <button type="button" onClick={() => setShowClaims((v) => !v)} className="w-full flex items-center gap-1.5 text-sm font-semibold text-left">
            {showClaims ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
            <Users className="w-4 h-4 text-violet-500" /> Who is changing what
            <span className="ml-auto text-[11px] font-normal text-[var(--text-muted)]">
              {Object.keys(byPath).length} file{Object.keys(byPath).length === 1 ? "" : "s"}
            </span>
          </button>
          {showClaims && (
            <>
          {Object.keys(byPath).length === 0 && <div className="text-xs text-[var(--text-muted)]">No live edits in this project.</div>}
          {Object.entries(byPath).map(([path, rows]) => {
            const contested = new Set(rows.map((r) => r.user.id)).size > 1 || rows.length > 1;
            return (
              <div key={path} className={`rounded-md border px-2 py-1.5 text-xs ${contested ? "border-amber-500/50" : "border-[var(--border-subtle)]"}`}>
                <div className="font-mono font-medium truncate flex items-center gap-1">
                  {contested && <AlertTriangle className="w-3 h-3 text-amber-500" />}
                  {path}
                </div>
                {rows.map((r) => (
                  <div key={r.session_id} className="flex items-center gap-1.5 mt-0.5 text-[11px]">
                    <span className="w-3.5 h-3.5 rounded-full text-[8px] text-white grid place-items-center" style={{ background: r.user.avatar_color }}>
                      {r.user.full_name[0]}
                    </span>
                    <span className={r.user.id === me?.id ? "font-semibold" : ""}>{r.user.id === me?.id ? "You" : r.user.full_name}</span>
                    <span className="text-[var(--text-muted)] truncate">
                      L{r.ranges.map((x: number[]) => (x[0] === x[1] ? x[0] : `${x[0]}-${x[1]}`)).join(",")}
                      {r.symbols?.length ? ` · ${r.symbols.slice(0, 2).join(", ")}` : ""}
                    </span>
                  </div>
                ))}
              </div>
            );
          })}
            </>
          )}
        </div>
        </aside>
      ) : (
        <aside className="lg:col-span-2 xl:col-span-1 xl:h-[var(--chat-h)]">
          <button
            type="button"
            onClick={togglePanel}
            title="Expand the team live view"
            aria-label="Expand the team live view"
            className="cc-card w-full h-full flex items-center justify-center gap-3 py-2 xl:min-h-[480px] xl:flex-col xl:justify-start xl:py-3 hover:bg-[var(--bg-muted)] text-[var(--text-muted)]"
          >
            <PanelRightOpen className="w-4 h-4" />
            <span className="text-[11px] font-semibold tracking-wide xl:[writing-mode:vertical-rl]">Team live view</span>
            {(data?.alerts || []).length > 0 && (
              <span className="w-5 h-5 rounded-full bg-rose-500 text-white text-[10px] grid place-items-center">{(data?.alerts || []).length}</span>
            )}
          </button>
        </aside>
      )}
    </div>
  );
}
