"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Calendar, MessageSquare, Send, Sparkles } from "lucide-react";
import { apiFetch } from "@/lib/api";

/** The discussion room attached to one conflict: messages, AI facilitator, summary. */
export function DiscussionThread({ roomId }: { roomId: string }) {
  const qc = useQueryClient();
  const [message, setMessage] = useState("");
  const [invokeAi, setInvokeAi] = useState(true);

  const roomQuery = useQuery({
    queryKey: ["discussions", "room", roomId],
    queryFn: () => apiFetch<Record<string, any>>(`/discussions/${roomId}`),
  });
  const room = roomQuery.data;

  async function sendMessage(e: React.FormEvent) {
    e.preventDefault();
    if (!room || !message.trim()) return;
    await apiFetch(`/discussions/${room.id}/messages`, {
      method: "POST",
      body: JSON.stringify({ content: message, invoke_facilitator: invokeAi }),
    });
    setMessage("");
    qc.invalidateQueries({ queryKey: ["discussions"] });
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
        <div className="mt-3 p-3 rounded-lg border border-teal-500/30 bg-teal-500/5 text-xs whitespace-pre-wrap">
          <div className="font-semibold mb-1 flex items-center gap-1.5 text-teal-700 dark:text-teal-300">
            <Sparkles className="w-3.5 h-3.5" />
            AI summary of the discussion
          </div>
          {room.ai_summary}
        </div>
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

      <div className="flex-1 overflow-y-auto py-4 space-y-3 max-h-[26rem]">
        {room.messages.map((m: Record<string, any>) => (
          <div
            key={m.id}
            className={`p-3 rounded-lg border text-sm ${
              m.sender_type === "ai_facilitator"
                ? "border-teal-500/30 bg-teal-500/5"
                : "border-[var(--border-subtle)] cc-muted"
            }`}
          >
            <div className="flex items-center justify-between gap-2 mb-1">
              <span className="text-xs font-semibold flex items-center gap-1.5">
                {m.sender_type === "ai_facilitator" && <Bot className="w-3.5 h-3.5 text-teal-500" />}
                {m.sender?.full_name}
              </span>
              <span className="text-[11px] text-[var(--text-muted)]">
                {new Date(m.created_at).toLocaleTimeString()}
              </span>
            </div>
            <div className="text-xs whitespace-pre-wrap leading-relaxed">{m.content}</div>
          </div>
        ))}
      </div>

      <form onSubmit={sendMessage} className="pt-3 border-t border-[var(--border-subtle)] space-y-2">
        <textarea
          className="cc-textarea"
          rows={2}
          placeholder="Share clarification, SLA constraints, or @mention a teammate..."
          value={message}
          onChange={(e) => setMessage(e.target.value)}
        />
        <div className="flex items-center justify-between">
          <label className="flex items-center gap-2 text-xs">
            <input
              type="checkbox"
              checked={invokeAi}
              onChange={(e) => setInvokeAi(e.target.checked)}
            />
            Ask AI Facilitator to respond & track consensus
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
