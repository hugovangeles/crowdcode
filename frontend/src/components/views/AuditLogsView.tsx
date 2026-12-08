"use client";

import { useQuery } from "@tanstack/react-query";
import { History } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useAppStore } from "@/lib/store";

export default function AuditLogsView() {
  const activeProjectId = useAppStore((s) => s.activeProjectId);
  const logs = useQuery({
    queryKey: ["audit-logs", activeProjectId],
    queryFn: () => apiFetch<Array<Record<string, any>>>(`/projects/${activeProjectId}/audit-logs`),
    enabled: !!activeProjectId,
  });

  return (
    <>
        <div className="space-y-5">
          <div>
            <h2 className="text-base font-semibold flex items-center gap-2">
              <History className="w-5 h-5 text-blue-500" />
              Immutable Audit Trail
            </h2>
            <p className="text-sm text-[var(--text-muted)]">
              End-to-end traceability from original prompt and conflict analysis to approvals, agent runs, and Git merges.
            </p>
          </div>

          <div className="cc-card p-4">
            <div className="cc-table-wrap">
              <table className="cc-table">
                <thead>
                  <tr>
                    <th scope="col">Timestamp</th>
                    <th scope="col">Actor</th>
                    <th scope="col">Action</th>
                    <th scope="col">Resource</th>
                    <th scope="col">Details</th>
                  </tr>
                </thead>
                <tbody>
                  {(logs.data || []).map((l) => (
                    <tr key={l.id}>
                      <td className="whitespace-nowrap text-xs text-[var(--text-muted)]">
                        {new Date(l.created_at).toLocaleString()}
                      </td>
                      <td className="text-xs font-mono">@{l.actor}</td>
                      <td className="text-xs font-semibold">{l.action}</td>
                      <td className="text-xs">
                        {l.resource_type} <span className="text-[var(--text-muted)]">{l.resource_id.slice(0, 8)}</span>
                      </td>
                      <td className="text-xs font-mono text-[var(--text-muted)]">
                        {JSON.stringify(l.details)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
    </>
  );
}
