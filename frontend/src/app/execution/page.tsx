"use client";

import { TabbedPage } from "@/components/TabbedPage";
import ExecutionQueueView from "@/components/views/ExecutionQueueView";
import RepositoryView from "@/components/views/RepositoryView";

export default function ExecutionPage() {
  return (
    <TabbedPage
      title="Execution"
      tabs={[
        { key: "tasks", label: "Tasks", render: () => <ExecutionQueueView /> },
        { key: "prs", label: "Pull requests & merge", render: () => <RepositoryView section="prs" /> },
      ]}
    />
  );
}
