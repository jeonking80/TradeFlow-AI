"use client";

import { Ban, Check } from "lucide-react";

import { CASE_STATUS_META, type CaseStatus } from "@/lib/types";
import { formatDateTime } from "./helpers";

/**
 * 정상 진행 경로. "확인 필요"는 모든 거래가 거치는 단계가 아니라
 * 접수 단계에서 잠시 멈춘 상태이므로 첫 단계의 변형으로 표시한다.
 */
const STEPPER_STATUSES: CaseStatus[] = [
  "RECEIVED",
  "WAITING_SUPPLIER_QUOTES",
  "QUOTATION_PENDING_APPROVAL",
  "APPROVED",
  "ORDERED",
  "INVOICED",
];

const STEP_LABELS: Partial<Record<CaseStatus, string>> = {
  RECEIVED: "요청 접수",
  WAITING_SUPPLIER_QUOTES: "공급업체 견적",
  QUOTATION_PENDING_APPROVAL: "견적 승인 대기",
  APPROVED: "견적 승인",
  ORDERED: "수주 확정",
  INVOICED: "송장 발행",
};

interface StatusStepperProps {
  status: CaseStatus;
  previousStatus?: CaseStatus | null;
  cancelReason?: string | null;
  cancelledAt?: string | null;
  /** 이 거래에서 거치지 않고 지나간 단계 (예: 전 품목 재고 보유 시 공급업체 견적) */
  skippedStatuses?: CaseStatus[];
}

function toStepIndex(status: CaseStatus | null): number {
  if (!status) return -1;
  if (status === "NEEDS_CLARIFICATION") return 0;
  return STEPPER_STATUSES.indexOf(status);
}

export function StatusStepper({
  status,
  previousStatus,
  cancelReason,
  cancelledAt,
  skippedStatuses = [],
}: StatusStepperProps) {
  const isCancelled = status === "CANCELLED";
  const effectiveStatus = isCancelled ? previousStatus ?? null : status;
  const currentIndex = toStepIndex(effectiveStatus);
  const needsClarification = effectiveStatus === "NEEDS_CLARIFICATION";
  const isFinished = status === "INVOICED";

  return (
    <div className="mt-5 space-y-3 border-t border-slate-100 pt-4">
      {isCancelled && (
        <div className="flex items-start gap-3 rounded-lg border border-rose-200 bg-rose-50/80 px-4 py-3 text-xs text-rose-900">
          <Ban className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 font-semibold">
              <span>종료된 거래입니다</span>
              {previousStatus && (
                <span className="font-normal text-rose-700">
                  · 종료 전 단계: {CASE_STATUS_META[previousStatus].labelKo}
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

      <div className="overflow-x-auto pb-1">
        <ol
          aria-label="거래 진행 단계"
          className={`flex min-w-[640px] items-start ${
            isCancelled ? "opacity-60" : ""
          }`}
        >
          {STEPPER_STATUSES.map((stepStatus, index) => {
            const isCurrent =
              !isCancelled && !isFinished && index === currentIndex;
            const isPast =
              !isCancelled &&
              currentIndex >= 0 &&
              (index < currentIndex || (isFinished && index === currentIndex));
            const isSkipped = isPast && skippedStatuses.includes(stepStatus);
            const isDone = isPast && !isSkipped;
            const wasLastBeforeCancel = isCancelled && index === currentIndex;
            const isWarn = isCurrent && needsClarification;
            const isLast = index === STEPPER_STATUSES.length - 1;
            const lineDone =
              !isCancelled && currentIndex >= 0 && index < currentIndex;

            const circleClass = isDone
              ? "border-emerald-500 bg-emerald-500 text-white"
              : isSkipped
                ? "border-dashed border-slate-300 bg-white text-slate-400"
                : isWarn
                  ? "border-amber-500 bg-amber-500 text-white ring-4 ring-amber-100"
                  : isCurrent
                    ? "border-sky-600 bg-sky-600 text-white ring-4 ring-sky-100"
                    : wasLastBeforeCancel
                      ? "border-rose-400 bg-white text-rose-600"
                      : "border-slate-300 bg-white text-slate-400";

            const labelClass = isWarn
              ? "font-semibold text-amber-800"
              : isCurrent
                ? "font-semibold text-sky-800"
                : isDone
                  ? "text-slate-700"
                  : wasLastBeforeCancel
                    ? "text-rose-700"
                    : "text-slate-400";

            return (
              <li
                key={stepStatus}
                aria-current={isCurrent ? "step" : undefined}
                className="relative flex flex-1 flex-col items-center px-1 text-center"
              >
                {!isLast && (
                  <span
                    aria-hidden="true"
                    className={`absolute left-1/2 top-3.5 h-0.5 w-full ${
                      lineDone ? "bg-emerald-400" : "bg-slate-200"
                    }`}
                  />
                )}
                <span
                  className={`relative z-10 flex h-7 w-7 items-center justify-center rounded-full border-2 text-[11px] font-bold ${circleClass}`}
                >
                  {isDone ? <Check className="h-3.5 w-3.5" /> : index + 1}
                </span>
                <span className={`mt-2 text-xs leading-tight ${labelClass}`}>
                  {STEP_LABELS[stepStatus]}
                </span>
                <span className="mt-0.5 h-4 text-[11px] leading-tight">
                  {isWarn ? (
                    <span className="font-medium text-amber-700">
                      고객 확인 필요
                    </span>
                  ) : isCurrent ? (
                    <span className="text-sky-600">진행 중</span>
                  ) : isSkipped ? (
                    <span className="text-slate-400">해당 없음</span>
                  ) : null}
                </span>
              </li>
            );
          })}
        </ol>
      </div>
    </div>
  );
}
