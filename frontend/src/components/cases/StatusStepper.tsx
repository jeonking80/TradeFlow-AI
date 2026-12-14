"use client";

import { Ban, Check } from "lucide-react";

import { CASE_STATUS_META, type CaseStatus } from "@/lib/types";
import { formatDateTime } from "./helpers";

const STEPPER_STATUSES: CaseStatus[] = [
  "RECEIVED",
  "NEEDS_CLARIFICATION",
  "WAITING_SUPPLIER_QUOTES",
  "QUOTATION_PENDING_APPROVAL",
  "APPROVED",
  "ORDERED",
  "INVOICED",
];

interface StatusStepperProps {
  status: CaseStatus;
  previousStatus?: CaseStatus | null;
  cancelReason?: string | null;
  cancelledAt?: string | null;
}

export function StatusStepper({
  status,
  previousStatus,
  cancelReason,
  cancelledAt,
}: StatusStepperProps) {
  const isCancelled = status === "CANCELLED";
  const effectiveStatus = isCancelled ? previousStatus ?? null : status;
  const currentIndex = effectiveStatus
    ? STEPPER_STATUSES.indexOf(effectiveStatus)
    : -1;

  return (
    <div className="mt-5 border-t border-slate-100 pt-4 space-y-3">
      {isCancelled && (
        <div className="flex flex-wrap items-start gap-3 rounded-lg border border-rose-200 bg-rose-50/80 px-4 py-3 text-xs text-rose-900">
          <Ban className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2 font-semibold">
              <span>거래 종료됨 (CANCELLED)</span>
              {previousStatus && (
                <span className="rounded bg-white/80 px-1.5 py-0.5 font-mono text-[10px] font-medium text-rose-700 border border-rose-200">
                  종료 전 상태: {CASE_STATUS_META[previousStatus].labelKo} ({previousStatus})
                </span>
              )}
              {cancelledAt && (
                <span className="font-normal text-rose-700">
                  · {formatDateTime(cancelledAt)}
                </span>
              )}
            </div>
            {cancelReason && (
              <p className="text-rose-800">종료 사유: {cancelReason}</p>
            )}
          </div>
        </div>
      )}

      <ol
        className={`grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7 ${
          isCancelled ? "opacity-60" : ""
        }`}
      >
        {STEPPER_STATUSES.map((stepStatus, index) => {
          const meta = CASE_STATUS_META[stepStatus];
          const isCurrent = !isCancelled && index === currentIndex;
          const isDone = !isCancelled && currentIndex >= 0 && index < currentIndex;
          const wasLastBeforeCancel = isCancelled && index === currentIndex;

          return (
            <li
              key={stepStatus}
              className={`rounded-lg border px-2.5 py-2 text-xs transition ${
                isCurrent
                  ? "border-sky-400 bg-sky-50/80 font-semibold text-sky-950 shadow-xs ring-1 ring-sky-200"
                  : isDone
                    ? "border-emerald-200 bg-emerald-50/60 text-emerald-900"
                    : wasLastBeforeCancel
                      ? "border-rose-300 bg-rose-50/50 text-rose-800"
                      : "border-slate-200 bg-slate-50/60 text-slate-500"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-[10px] opacity-80">
                  0{index + 1}
                </span>
                {isDone ? (
                  <span className="flex h-4 w-4 items-center justify-center rounded-full bg-emerald-500 text-white">
                    <Check className="h-2.5 w-2.5" />
                  </span>
                ) : (
                  <span
                    className={`h-2 w-2 rounded-full ${
                      isCurrent
                        ? "bg-sky-500"
                        : wasLastBeforeCancel
                          ? "bg-rose-400"
                          : "bg-slate-300"
                    }`}
                  />
                )}
              </div>
              <div className="mt-1 truncate">{meta.labelKo}</div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
