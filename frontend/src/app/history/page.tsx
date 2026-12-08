"use client";

import { TabbedPage } from "@/components/TabbedPage";
import AnalyticsView from "@/components/views/AnalyticsView";
import AuditLogsView from "@/components/views/AuditLogsView";
import DecisionsView from "@/components/views/DecisionsView";
import ProjectStateView from "@/components/views/ProjectStateView";

export default function HistoryPage() {
  return (
    <TabbedPage
      title="History"
      subtitle="What was decided, what the project looks like now, how the team is doing, and who did what."
      tabs={[
        { key: "decisions", label: "Decisions", render: () => <DecisionsView /> },
        { key: "state", label: "Project state", render: () => <ProjectStateView /> },
        { key: "analytics", label: "Analytics", render: () => <AnalyticsView /> },
        { key: "audit", label: "Audit log", render: () => <AuditLogsView /> },
      ]}
    />
  );
}
