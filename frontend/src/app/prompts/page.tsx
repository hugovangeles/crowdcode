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
        description="Work with the coding agent in a conversation; CrowdCode checks every message and every edit against your teammates' work as it happens."
      >
        <Suspense fallback={null}>
          <SessionsView />
        </Suspense>
      </AppShell>
    </AuthGate>
  );
}
