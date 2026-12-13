"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Calendar, MessageSquare, Send, Sparkles } from "lucide-react";
import { apiFetch } from "@/lib/api";

/** The discussion room attached to one conflict: messages, AI facilitator, summary. */
export function DiscussionThread({ roomId }: { roomId: string }) {
  const qc = useQueryClient();
  const [message, setMessage] = useState("");
  const [invokeAi, setInvokeAi] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  const roomQuery = useQuery({
    queryKey: ["discussions", "room", roomId],
    queryFn: () => apiFetch<Record<string, any>>(`/discussions/${roomId}`),
  });
  const room = roomQuery.data;
  const listRef = useRef<HTMLDivElement>(null);
  const count = room?.messages?.length ?? 0;
  // Keep the newest message in view: on load, when someone posts, and right after you send.
  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [count]);

  async function sendMessage(e: React.FormEvent) {
    e.preventDefault();
    if (!room || !message.trim()) return;
    await apiFetch(`/discussions/${room.id}/messages`, {
      method: "POST",
      body: JSON.stringify({ content: message, invoke_facilitator: invokeAi }),
    });
    setMessage("");
    await qc.invalidateQueries({ queryKey: ["discussions"] });
    requestAnimationFrame(() => listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" }));
  }

  async function triggerSummarize() {
    if (!room) return;
    await apiFetch(`/discussions/${room.id}/summarize`, { method: "POST" });
    qc.invalidateQueries({ queryKey: ["discussions"] });
  }

  if (!room) {
    return <div className="cc-card p-5 text-sm text-[var(--text-muted)]">Loading discussion…</div>;
  }

  return (
    <div className="cc-card p-5 flex flex-col min-h-[32rem]">
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[var(--border-subtle)]">
        <div>
          <h2 className="font-bold text-base flex items-center gap-1.5">
            <MessageSquare className="w-4 h-4 text-blue-500" />
            Discussion room
          </h2>
          <div className="text-xs text-[var(--text-muted)]">
            Participants: {room.participants.map((p: Record<string, any>) => p.full_name).join(", ")}
          </div>
        </div>
        <button
          type="button"
          onClick={triggerSummarize}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-[var(--border-subtle)] text-xs font-semibold hover:bg-[var(--bg-muted)]"
        >
          <Sparkles className="w-3.5 h-3.5 text-blue-500" />
          AI Summarize & Meeting Check
        </button>
      </div>

      {room.ai_summary && (
        <details className="mt-3 rounded-lg border border-teal-500/30 bg-teal-500/5 text-xs">
          <summary className="cursor-pointer px-3 py-2 font-semibold flex items-center gap-1.5 text-teal-700 dark:text-teal-300">
            <Sparkles className="w-3.5 h-3.5" />
            AI summary of the discussion
          </summary>
          <div className="px-3 pb-3 whitespace-pre-wrap">{room.ai_summary}</div>
        </details>
      )}

      {room.meeting_recommendation?.recommended && (
        <div className="mt-3 p-3 rounded-lg border border-amber-500/30 bg-amber-500/5 text-xs space-y-1">
          <div className="font-semibold flex items-center gap-1.5 text-amber-600 dark:text-amber-400">
            <Calendar className="w-3.5 h-3.5" />
            Meeting Recommended ({room.meeting_recommendation.estimated_duration_minutes} min)
          </div>
          <p>{room.meeting_recommendation.why}</p>
          <p className="text-[var(--text-muted)]">{room.meeting_recommendation.calendar_note}</p>
        </div>
      )}

      <div ref={listRef} className="flex-1 overflow-y-auto py-4 space-y-3 max-h-[26rem]">
        {room.messages.map((m: Record<string, any>) => {
          if (m.sender_type === "ai_facilitator") {
            // The room is for people: AI notes stay small and fold long text.
            const long = (m.content || "").length > 160;
            const open = expanded[m.id];
            return (
              <div key={m.id} className="flex items-start gap-1.5 px-1 text-[11px] text-[var(--text-muted)]">
                <Bot className="w-3.5 h-3.5 text-teal-500 shrink-0 mt-px" />
                <div className="min-w-0">
                  <span className={`whitespace-pre-wrap ${long && !open ? "line-clamp-2" : ""}`}>{m.content}</span>
                  {long && (
                    <button
                      type="button"
                      onClick={() => setExpanded((p) => ({ ...p, [m.id]: !open }))}
                      className="underline hover:text-teal-500"
                    >
                      {open ? "Show less" : "Show more"}
                    </button>
                  )}
                </div>
              </div>
            );
          }
          return (
            <div key={m.id} className="p-3 rounded-lg border text-sm border-[var(--border-subtle)] cc-muted">
              <div className="flex items-center justify-between gap-2 mb-1">
                <span className="text-xs font-semibold">{m.sender?.full_name}</span>
                <span className="text-[11px] text-[var(--text-muted)]">{new Date(m.created_at).toLocaleTimeString()}</span>
              </div>
              <div className="text-sm whitespace-pre-wrap leading-relaxed">{m.content}</div>
            </div>
          );
        })}
      </div>

      <form onSubmit={sendMessage} className="pt-3 border-t border-[var(--border-subtle)] space-y-2">
        <textarea
          className="cc-textarea"
          rows={2}
          placeholder="Share clarification, SLA constraints, or @mention a teammate... (Enter to send, Shift+Enter for a new line)"
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={(e) => {
            // Enter sends, Shift+Enter adds a line; never send while an IME (e.g. Chinese input) is composing.
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
              e.preventDefault();
              if (message.trim()) e.currentTarget.form?.requestSubmit();
            }
          }}
        />
        <div className="flex items-center justify-between">
          <label className="flex items-center gap-2 text-xs">
            <input
              type="checkbox"
              checked={invokeAi}
              onChange={(e) => setInvokeAi(e.target.checked)}
            />
            Ask the AI to chime in (one or two lines)
          </label>
          <button
            type="submit"
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-semibold"
          >
            <Send className="w-3.5 h-3.5" />
            Send Message
          </button>
        </div>
      </form>
    </>
    </div>
  );
}
