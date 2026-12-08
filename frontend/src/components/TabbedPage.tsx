"use client";

import { Suspense } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { AuthGate } from "@/components/AuthGate";
import { AppShell } from "@/components/AppShell";

export interface TabDef {
  key: string;
  label: string;
  render: () => React.ReactNode;
}

function Tabs({ title, subtitle, tabs }: { title: string; subtitle: string; tabs: TabDef[] }) {
  const params = useSearchParams();
  const pathname = usePathname();
  const current = tabs.find((t) => t.key === params.get("tab")) || tabs[0];
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-bold">{title}</h1>
        <p className="text-sm text-[var(--text-muted)]">{subtitle}</p>
      </div>
      <div role="tablist" className="flex gap-1 border-b border-[var(--border-subtle)] overflow-x-auto">
        {tabs.map((t) => (
          <Link
            key={t.key}
            role="tab"
            aria-selected={t.key === current.key}
            href={`${pathname}?tab=${t.key}`}
            className={`px-3.5 py-2 text-sm font-medium border-b-2 -mb-px whitespace-nowrap ${
              t.key === current.key
                ? "border-blue-600 text-blue-600 dark:text-blue-400"
                : "border-transparent text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            }`}
          >
            {t.label}
          </Link>
        ))}
      </div>
      <div key={current.key}>{current.render()}</div>
    </div>
  );
}

export function TabbedPage(props: { title: string; subtitle: string; tabs: TabDef[] }) {
  return (
    <AuthGate>
      <AppShell>
        <Suspense fallback={null}>
          <Tabs {...props} />
        </Suspense>
      </AppShell>
    </AuthGate>
  );
}
