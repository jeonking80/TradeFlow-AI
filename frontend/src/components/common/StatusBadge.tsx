"use client";

import { CASE_STATUS_META, type CaseStatus } from "@/lib/types";

interface StatusBadgeProps {
  status: CaseStatus;
  showCode?: boolean;
}

export function StatusBadge({ status, showCode = false }: StatusBadgeProps) {
  const meta = CASE_STATUS_META[status];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.badgeClass}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
      <span>{meta.labelKo}</span>
      {showCode && (
        <span className="font-mono text-[10px] opacity-75">({status})</span>
      )}
    </span>
  );
}
