"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Calendar, Send, Sparkles } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { StatusBadge } from "@/components/StatusBadge";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function DiscussionsPage() {
  const qc = useQueryClient();
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const [selectedRoomId, setSelectedRoomId] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [invokeAi, setInvokeAi] = useState(true);

  const rooms = useQuery({
    queryKey: ["discussions", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/discussions`),
    enabled: !!activeProjectId,
  });

  const activeRoom =
    (rooms.data || []).find((r) => r.id === selectedRoomId) || (rooms.data || [])[0] || null;

  async function sendMessage(e: React.FormEvent) {
    e.preventDefault();
    if (!activeRoom || !message.trim()) return;
    await apiFetch(`/discussions/${activeRoom.id}/messages`, {
      method: "POST",
      body: JSON.stringify({ content: message, invoke_facilitator: invokeAi }),
    });
    setMessage("");
    qc.invalidateQueries({ queryKey: ["discussions"] });
  }

  async function triggerSummarize() {
    if (!activeRoom) return;
    await apiFetch(`/discussions/${activeRoom.id}/summarize`, { method: "POST" });
    qc.invalidateQueries({ queryKey: ["discussions"] });
  }

  return (
    <AuthGate>
      <AppShell>
        <div className="grid lg:grid-cols-3 gap-5">
          {/* Room list */}
          <div className="cc-card p-4 space-y-3">
            <h1 className="text-base font-bold">Discussion Rooms</h1>
            {(rooms.data || []).length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">
                Discussion Rooms are created automatically when semantic conflicts are detected.
              </p>
            ) : (
              <div className="space-y-2">
                {(rooms.data || []).map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    onClick={() => setSelectedRoomId(r.id)}
                    className={`w-full text-left p-3 rounded-lg border transition ${
                      activeRoom?.id === r.id
                        ? "border-blue-500 bg-blue-500/5"
                        : "border-[var(--border-subtle)] hover:bg-[var(--bg-muted)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold truncate">{r.title}</span>
                      <StatusBadge value={r.status} />
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)] mt-1">
                      {r.participants.length} participants • {r.messages.length} messages
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Active Room */}
          <div className="cc-card p-5 lg:col-span-2 flex flex-col min-h-[32rem]">
            {!activeRoom ? (
              <div className="m-auto text-sm text-[var(--text-muted)]">Select a Discussion Room to view conversation.</div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[var(--border-subtle)]">
                  <div>
                    <h2 className="font-bold text-base">{activeRoom.title}</h2>
                    <div className="text-xs text-[var(--text-muted)]">
                      Participants: {activeRoom.participants.map((p: Record<string, any>) => p.full_name).join(", ")}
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

                {activeRoom.meeting_recommendation?.recommended && (
                  <div className="mt-3 p-3 rounded-lg border border-amber-500/30 bg-amber-500/5 text-xs space-y-1">
                    <div className="font-semibold flex items-center gap-1.5 text-amber-600 dark:text-amber-400">
                      <Calendar className="w-3.5 h-3.5" />
                      Meeting Recommended ({activeRoom.meeting_recommendation.estimated_duration_minutes} min)
                    </div>
                    <p>{activeRoom.meeting_recommendation.why}</p>
                    <p className="text-[var(--text-muted)]">{activeRoom.meeting_recommendation.calendar_note}</p>
                  </div>
                )}

                <div className="flex-1 overflow-y-auto py-4 space-y-3 max-h-[26rem]">
                  {activeRoom.messages.map((m: Record<string, any>) => (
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
            )}
          </div>
        </div>
      </AppShell>
    </AuthGate>
  );
}
