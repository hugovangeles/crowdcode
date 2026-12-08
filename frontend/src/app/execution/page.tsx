"use client";

import { TabbedPage } from "@/components/TabbedPage";
import ExecutionQueueView from "@/components/views/ExecutionQueueView";
import RepositoryView from "@/components/views/RepositoryView";

export default function ExecutionPage() {
  return (
    <TabbedPage
      title="Execution"
      subtitle="Approved decisions become coding tasks. The Central Coding Agent implements them on isolated branches, and each result is reviewed and merged here."
      tabs={[
        { key: "tasks", label: "Tasks", render: () => <ExecutionQueueView /> },
        { key: "prs", label: "Pull requests & merge", render: () => <RepositoryView section="prs" /> },
      ]}
    />
  );
}
