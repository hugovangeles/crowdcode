"use client";

import { Suspense } from "react";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import SessionsView from "@/components/views/SessionsView";

export default function PromptsPage() {
  return (
    <AuthGate>
      <AppShell
        wide
        title="Prompts"
      >
        <Suspense fallback={null}>
          <SessionsView />
        </Suspense>
      </AppShell>
    </AuthGate>
  );
}
