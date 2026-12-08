"use client";

const STYLES: Record<string, string> = {
  // Intent & conflict & decision & task statuses
  Completed: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  Approved: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  Merged: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  passed: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  connected: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  available: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  Resolved: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  Ready: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  Queued: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  Active: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  Open: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  "Awaiting Approval": "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  "Awaiting Merge": "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  "In Discussion": "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  Validating: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  High: "bg-orange-500/15 text-orange-600 dark:text-orange-400 border-orange-500/30",
  high: "bg-orange-500/15 text-orange-600 dark:text-orange-400 border-orange-500/30",
  Critical: "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30",
  "Conflict Detected": "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30",
  Failed: "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30",
  failed: "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30",
  blocked: "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30",
  Rejected: "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30",
  Conflict: "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30",
  "Needs Clarification": "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  "Requires Human Input": "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30",
  Blocked: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  Paused: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30",
  Cancelled: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30",
  Closed: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30",
  skipped: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30",
  running: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  Preparing: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  Implementing: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  Testing: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  Reviewing: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
  fallback: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  Draft: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30",
  not_connected: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30",
  unavailable: "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30",
  Superseded: "bg-purple-500/15 text-purple-600 dark:text-purple-400 border-purple-500/30",
};

export function StatusBadge({ value }: { value: string }) {
  const cls =
    STYLES[value] ||
    "bg-slate-500/15 text-slate-600 dark:text-slate-300 border-slate-500/30";
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium border whitespace-nowrap ${cls}`}
    >
      {value}
    </span>
  );
}
