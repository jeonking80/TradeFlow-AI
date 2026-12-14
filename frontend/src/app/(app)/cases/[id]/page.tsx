"use client";

import { use, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  Bot,
  Calculator,
  CheckCircle2,
  FileSearch,
  FileText,
  Scale,
  ShieldAlert,
  Truck,
  XCircle,
} from "lucide-react";

import { StatusBadge } from "@/components/common/StatusBadge";
import { useAuth } from "@/lib/auth";
import { CASE_STATUS_META, type CaseStatus } from "@/lib/types";

type CaseTabKey =
  | "overview"
  | "supplier-quotes"
  | "quotation"
  | "po-invoice"
  | "agent-logs";

const STEPPER_STATUSES: CaseStatus[] = [
  "RECEIVED",
  "NEEDS_CLARIFICATION",
  "WAITING_SUPPLIER_QUOTES",
  "QUOTATION_PENDING_APPROVAL",
  "APPROVED",
  "ORDERED",
  "INVOICED",
];

const CASE_TABS: Array<{
  key: CaseTabKey;
  label: string;
  icon: typeof FileSearch;
}> = [
  { key: "overview", label: "Overview & OCR", icon: FileSearch },
  { key: "supplier-quotes", label: "Supplier Quotes", icon: Scale },
  { key: "quotation", label: "Quotation & Approval", icon: Calculator },
  { key: "po-invoice", label: "PO & Invoice", icon: Truck },
  { key: "agent-logs", label: "Agent Logs", icon: Bot },
];

export default function CaseDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const { isManager } = useAuth();
  const [activeTab, setActiveTab] = useState<CaseTabKey>("overview");
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const currentStatus: CaseStatus = "RECEIVED";
  const hasErpSyncedPo = false;
  const currentIndex = STEPPER_STATUSES.indexOf(currentStatus);

  const isTerminalStatus =
    (currentStatus as CaseStatus) === "INVOICED" ||
    (currentStatus as CaseStatus) === "CANCELLED";
  const requiresManagerToCancel =
    (currentStatus as CaseStatus) === "ORDERED" && hasErpSyncedPo;
  const canCancel =
    !isTerminalStatus && (!requiresManagerToCancel || isManager);

  return (
    <div className="space-y-5">
      {/* Breadcrumb & Top Case Header */}
      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <Link
              href="/cases"
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              거래 건 목록으로 돌아가기
            </Link>
            <div className="mt-2 flex flex-wrap items-center gap-3">
              <h2 className="text-xl font-bold tracking-tight text-slate-900">
                CASE #{id}
              </h2>
              <StatusBadge status={currentStatus} showCode />
              <span className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-600">
                FOB Busan · USD
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              거래 건 상세 API(`GET /api/v1/cases/{id}`)는 STEP 5에서 연결됩니다.
            </p>
          </div>

          {/* Human-Only Action Bar */}
          <div className="flex flex-wrap items-center gap-2">
            <Link
              href="/agent"
              className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs font-semibold text-sky-700 transition hover:bg-sky-100"
            >
              <Bot className="h-3.5 w-3.5" />
              AI Agent 실행 / 재개
            </Link>
            <button
              type="button"
              disabled
              title="견적 승인(APPROVED) 상태에서만 수주 확정이 가능합니다"
              className="inline-flex cursor-not-allowed items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-100 px-3 py-2 text-xs font-semibold text-slate-400"
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              수주 확정
            </button>
            <button
              type="button"
              disabled={!canCancel}
              onClick={() =>
                setActionNotice(
                  "거래 종료 모달 및 API(POST /api/v1/cases/{id}/cancel)는 STEP 5에서 연결됩니다. 일반 상태는 STAFF/MANAGER 모두 종료 가능하며, ORDERED + ERP_SYNCED PO 보유 시에만 MANAGER 전용입니다.",
                )
              }
              title={
                isTerminalStatus
                  ? "이미 완료(INVOICED) 또는 종료(CANCELLED)된 거래 건입니다"
                  : requiresManagerToCancel && !isManager
                    ? "MANAGER 권한이 필요합니다"
                    : "거래 종료 사유 입력 후 취소 처리 (STEP 5 연결 예정)"
              }
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-semibold transition ${
                canCancel
                  ? "border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100"
                  : "cursor-not-allowed border-rose-200 bg-rose-50/50 text-rose-400"
              }`}
            >
              <XCircle className="h-3.5 w-3.5" />
              거래 종료
            </button>
          </div>
        </div>

        {actionNotice && (
          <div className="mt-4 rounded-lg border border-sky-200 bg-sky-50 px-3.5 py-2.5 text-xs text-sky-800">
            {actionNotice}
          </div>
        )}

        {/* 7-Step Horizontal Status Stepper */}
        <div className="mt-5 border-t border-slate-100 pt-4">
          <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
            {STEPPER_STATUSES.map((status, index) => {
              const meta = CASE_STATUS_META[status];
              const isCurrent = index === currentIndex;
              const isDone = index < currentIndex;
              return (
                <li
                  key={status}
                  className={`rounded-lg border px-2.5 py-2 text-xs ${
                    isCurrent
                      ? "border-sky-400 bg-sky-50/70 font-semibold text-sky-900"
                      : isDone
                        ? "border-emerald-200 bg-emerald-50/50 text-emerald-800"
                        : "border-slate-200 bg-slate-50/60 text-slate-500"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[10px]">0{index + 1}</span>
                    <span
                      className={`h-2 w-2 rounded-full ${
                        isCurrent
                          ? "bg-sky-500"
                          : isDone
                            ? "bg-emerald-500"
                            : "bg-slate-300"
                      }`}
                    />
                  </div>
                  <div className="mt-1 truncate">{meta.labelKo}</div>
                </li>
              );
            })}
          </ol>
        </div>
      </div>

      {/* 5-Tab Workspace Navigation */}
      <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="flex overflow-x-auto border-b border-slate-200 px-3">
          {CASE_TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => setActiveTab(tab.key)}
                className={`inline-flex shrink-0 items-center gap-2 border-b-2 px-4 py-3.5 text-xs font-semibold transition ${
                  active
                    ? "border-sky-600 text-sky-700"
                    : "border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-800"
                }`}
              >
                <Icon className="h-4 w-4" />
                {tab.label}
              </button>
            );
          })}
        </div>

        {/* Active Tab Content */}
        <div className="p-6">
          {activeTab === "overview" && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold text-slate-900">
                  OCR 추출 검토 · 품목별 ERP 가용재고 판정 · 미해결 확인 요청
                </h3>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
                  부분 출고 불가 (부족 시 전량 PROCUREMENT)
                </span>
              </div>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 p-5">
                  <div className="flex items-center gap-2 text-xs font-bold text-slate-800">
                    <FileText className="h-4 w-4 text-sky-600" />
                    업로드 RFQ 문서 & OCR 검토 폼
                  </div>
                  <p className="mt-1.5 text-xs text-slate-500">
                    추출 방식(`PYMUPDF`/`TESSERACT_OCR`/`OPENPYXL`), OCR
                    신뢰도(0~100%), 불확실 필드 하이라이트 및 담당자 확정 UI가
                    STEP 4에서 연결됩니다.
                  </p>
                </div>
                <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 p-5">
                  <div className="flex items-center gap-2 text-xs font-bold text-slate-800">
                    <ShieldAlert className="h-4 w-4 text-amber-600" />
                    미해결 확인 요청 (Pending Clarifications)
                  </div>
                  <p className="mt-1.5 text-xs text-slate-500">
                    품목 불일치, 신규 거래처, 단가 미등록 등 Agent가 중단한 확인
                    요청에 응답하고 이전 상태로 복귀하는 카드가 STEP 6에서
                    연결됩니다.
                  </p>
                </div>
              </div>
            </div>
          )}

          {activeTab === "supplier-quotes" && (
            <div className="space-y-3">
              <h3 className="text-sm font-bold text-slate-900">
                공급업체 견적 요청서(SRFQ) · 회신 비교 매트릭스 · 공급업체 선정
              </h3>
              <p className="text-xs text-slate-500">
                STEP 5에서 영문 SRFQ PDF 다운로드, 공급업체 회신 업로드, 결정론적
                단가·납기·원산지 불일치 비교 및 `SINGLE`/`SPLIT` 공급업체 선정
                확정 UI가 연결됩니다.
              </p>
            </div>
          )}

          {activeTab === "quotation" && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-bold text-slate-900">
                  고객 견적서 (Quotation) · 마진 검증 · 승인/반려
                </h3>
                <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-[11px] font-semibold text-indigo-700">
                  기본 마크업 25.00% · 최저 매출총이익률 15.00%
                </span>
              </div>
              <p className="text-xs text-slate-500">
                결정론적 Python(`Decimal`) 마크업 계산, 버전 이력(`SUPERSEDED` →
                `version + 1`), CIF 수동 부대비용 확정, 저마진 `MANAGER` 전용
                승인 가드, ReportLab 영문 견적서 PDF 및 회신 이메일 초안이 STEP
                5에서 연결됩니다.
              </p>
            </div>
          )}

          {activeTab === "po-invoice" && (
            <div className="space-y-3">
              <h3 className="text-sm font-bold text-slate-900">
                발주서 (PO · Mock ERP 멱등성 등록) 및 상업송장 (Commercial
                Invoice)
              </h3>
              <p className="text-xs text-slate-500">
                발주서에는 `fulfillment_source = PROCUREMENT` 품목만 포함되며,
                RFC 4122 UUID `Idempotency-Key`로 Mock ERP 중복 발주를 차단합니다.
                상업송장 발행 완료 시 거래 건이 `INVOICED`로 전이됩니다.
              </p>
            </div>
          )}

          {activeTab === "agent-logs" && (
            <div className="space-y-3">
              <h3 className="text-sm font-bold text-slate-900">
                AI Agent 실행 및 도구 호출 감사 로그
              </h3>
              <p className="text-xs text-slate-500">
                해당 거래 건(`CASE #{id}`)의 모든 `agent_runs` 및
                `agent_tool_calls` 입출력 JSON 감사 타임라인이 STEP 6에서
                표시됩니다.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
