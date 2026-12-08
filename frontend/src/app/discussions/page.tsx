"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { apiFetch } from "@/lib/api";

/** Discussion rooms now live inside each conflict. Old links are forwarded there. */
function Forward() {
  const router = useRouter();
  const roomId = useSearchParams().get("room");
  useEffect(() => {
    if (!roomId) {
      router.replace("/conflicts");
      return;
    }
    apiFetch<{ conflict_id: string | null }>(`/discussions/${roomId}`)
      .then((room) => router.replace(room.conflict_id ? `/conflicts/${room.conflict_id}` : "/conflicts"))
      .catch(() => router.replace("/conflicts"));
  }, [roomId, router]);
  return null;
}

export default function DiscussionsRedirect() {
  return (
    <Suspense fallback={null}>
      <Forward />
    </Suspense>
  );
}
