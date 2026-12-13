"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import { ConflictDetail } from "@/components/views/ConflictDetail";
import { DiscussionThread } from "@/components/views/DiscussionThread";
import { apiFetch } from "@/lib/api";

export default function ConflictRoomPage() {
  const { id } = useParams<{ id: string }>();
  const conflict = useQuery({
    queryKey: ["conflict", id],
    queryFn: () => apiFetch<Record<string, any>>(`/conflicts/${id}`),
    enabled: !!id,
  });

  return (
    <AuthGate>
      <AppShell>
        <div className="space-y-4">
          <Link
            href="/conflicts"
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            All conflicts
          </Link>
          {conflict.isError ? (
            <div className="cc-card p-6 text-sm text-rose-500">
              {conflict.error instanceof Error ? conflict.error.message : "Could not load this conflict."}
            </div>
          ) : !conflict.data ? (
            <div className="cc-card p-6 text-sm text-[var(--text-muted)]">Loading conflict…</div>
          ) : (
            // Discuss first (left), then decide (right).
            <div className="grid xl:grid-cols-5 gap-5 items-start">
              <div className="xl:col-span-3">
                {conflict.data.room_id ? (
                  <DiscussionThread roomId={conflict.data.room_id} />
                ) : (
                  <div className="cc-card p-5 text-sm text-[var(--text-muted)]">
                    This conflict has no discussion room.
                  </div>
                )}
              </div>
              <div className="xl:col-span-2 xl:sticky xl:top-20">
                <ConflictDetail c={conflict.data} />
              </div>
            </div>
          )}
        </div>
      </AppShell>
    </AuthGate>
  );
}
