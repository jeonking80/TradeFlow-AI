"use client";

import { CASE_STATUS_META, type CaseStatus } from "@/lib/types";

interface StatusBadgeProps {
  status: CaseStatus;
  /** 예전 호출부 호환용. 화면에는 한글 상태명만 표시합니다. */
  showCode?: boolean;
}

export function StatusBadge({ status }: StatusBadgeProps) {
  const meta = CASE_STATUS_META[status];
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.badgeClass}`}
    >
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${meta.dotClass}`} />
      <span>{meta.labelKo}</span>
    </span>
  );
}
