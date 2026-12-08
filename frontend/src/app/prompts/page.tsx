"use client";

import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";
import PromptsView from "@/components/views/PromptsView";

export default function PromptsPage() {
  return (
    <AuthGate>
      <AppShell>
        <PromptsView />
      </AppShell>
    </AuthGate>
  );
}
