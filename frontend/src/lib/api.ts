"use client";

import { useAppStore } from "./store";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

export const WS_BASE =
  process.env.NEXT_PUBLIC_WS_URL || "ws://127.0.0.1:8000/ws";

export class ApiError extends Error {
  status: number;
  /** Per-field messages from a validation error, keyed by the request field name. */
  fieldErrors: Record<string, string>;
  constructor(message: string, status: number, fieldErrors: Record<string, string> = {}) {
    super(message);
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

interface ValidationIssue {
  type?: string;
  loc?: Array<string | number>;
  msg?: string;
  ctx?: Record<string, unknown>;
}

function fieldLabel(field: string): string {
  const words = field.replace(/_/g, " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Turns one FastAPI/pydantic validation issue into a sentence a person can act on. */
function describeIssue(issue: ValidationIssue): string {
  const ctx = issue.ctx || {};
  switch (issue.type) {
    case "missing":
      return "is required";
    case "string_too_short":
      return Number(ctx.min_length) === 1
        ? "cannot be empty"
        : `must be at least ${ctx.min_length} characters (you entered fewer)`;
    case "string_too_long":
      return `must be at most ${ctx.max_length} characters`;
    case "value_error":
      if (String(issue.msg || "").includes("email")) return "is not a valid email address";
      break;
  }
  return String(issue.msg || "is invalid").replace(/^Value error, /, "");
}

/** Reads an error body ({detail: string} or a 422 issue list) into a message plus per-field errors. */
function parseErrorBody(data: unknown, status: number): { message: string; fieldErrors: Record<string, string> } {
  const detail = (data as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return { message: detail, fieldErrors: {} };
  if (Array.isArray(detail)) {
    const fieldErrors: Record<string, string> = {};
    const lines: string[] = [];
    for (const raw of detail as ValidationIssue[]) {
      const loc = (raw.loc || []).filter((p) => p !== "body");
      const field = loc.length ? String(loc[loc.length - 1]) : "";
      const text = describeIssue(raw);
      if (field && !fieldErrors[field]) fieldErrors[field] = `${fieldLabel(field)} ${text}.`;
      lines.push(field ? `${fieldLabel(field)} ${text}.` : `${text}.`);
    }
    return { message: lines.join(" ") || `Request failed (HTTP ${status})`, fieldErrors };
  }
  if (detail && typeof detail === "object") {
    const msg = (detail as { message?: unknown }).message;
    return { message: typeof msg === "string" ? msg : JSON.stringify(detail), fieldErrors: {} };
  }
  return { message: data ? JSON.stringify(data) : `Request failed (HTTP ${status})`, fieldErrors: {} };
}

export async function apiFetch<T = unknown>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = useAppStore.getState().token;
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });
  if (!resp.ok) {
    const text = await resp.text();
    let parsed: { message: string; fieldErrors: Record<string, string> };
    try {
      parsed = parseErrorBody(JSON.parse(text), resp.status);
    } catch {
      parsed = { message: text || `Request failed (HTTP ${resp.status})`, fieldErrors: {} };
    }
    // A 401 on an authenticated call means the session expired; a failed sign-in has no token to drop.
    if (resp.status === 401 && token) {
      useAppStore.getState().logout();
    }
    throw new ApiError(parsed.message, resp.status, parsed.fieldErrors);
  }
  return resp.json() as Promise<T>;
}
