"use client";

import { useState } from "react";
import {
  FileCheck2,
  FolderSearch,
  Inbox,
  RefreshCw,
  ShieldCheck,
  UploadCloud,
} from "lucide-react";

type DocumentsTab = "automation" | "archive";

export default function DocumentsInboxPage() {
  const [activeTab, setActiveTab] = useState<DocumentsTab>("automation");
  const [selectedCaseId, setSelectedCaseId] = useState("CASE-2026-001");
  const [dropNotice, setDropNotice] = useState<string | null>(null);

  function handleSimulatedDrop(inboxType: "CUSTOMER_RFQ" | "SUPPLIER_QUOTE") {
    setDropNotice(
      inboxType === "CUSTOMER_RFQ"
        ? "Customer RFQ Dropzone 시뮬레이터(POST /api/v1/automation/inbox/drop)는 STEP 4·8에서 SHA-256 중복 차단 및 OCR/Agent 파이프라인과 연결됩니다."
        : `Supplier Quote Dropzone(${selectedCaseId})은 STEP 4·8에서 단가·납기·원산지 자동 추출 및 비교 갱신 파이프라인과 연결됩니다.`,
    );
  }

  return (
    <div className="space-y-5">
      {/* Sub-Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setActiveTab("automation")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "automation"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Inbox className="h-3.5 w-3.5" />
            Automation Inbox (RPA Simulator)
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("archive")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "archive"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <FileCheck2 className="h-3.5 w-3.5" />
            Document Archive & OCR Review
          </button>
        </div>

        <button
          type="button"
          onClick={() =>
            setDropNotice(
              "로컬 감시 폴더 스캔 API(POST /api/v1/automation/scan-inbox)는 STEP 8에서 활성화됩니다.",
            )
          }
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 shadow-sm transition hover:bg-slate-50"
        >
          <FolderSearch className="h-3.5 w-3.5 text-sky-600" />
          로컬 폴더 수동 스캔
        </button>
      </div>

      {dropNotice && (
        <div className="rounded-lg border border-sky-200 bg-sky-50 px-4 py-3 text-xs text-sky-800">
          {dropNotice}
        </div>
      )}

      {activeTab === "automation" ? (
        <div className="space-y-6">
          {/* Two RPA Dropzones */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            {/* Customer RFQ Dropzone */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between">
                <div>
                  <span className="rounded bg-sky-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-sky-700">
                    CUSTOMER_RFQ
                  </span>
                  <h2 className="mt-1.5 text-sm font-bold text-slate-900">
                    Customer RFQ Inbox (고객 견적 요청 자동 접수)
                  </h2>
                </div>
                <ShieldCheck className="h-5 w-5 text-emerald-500" />
              </div>
              <p className="mt-1 text-xs text-slate-500">
                파일 투입 → SHA-256 중복 차단 → PyMuPDF/Tesseract OCR → Gemini
                Structured Output(`tools=[]`) → Case 생성 & Agent 자동 실행
              </p>

              <button
                type="button"
                onClick={() => handleSimulatedDrop("CUSTOMER_RFQ")}
                className="mt-4 flex w-full flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50/70 px-6 py-9 text-center transition hover:border-sky-400 hover:bg-sky-50/40"
              >
                <UploadCloud className="h-8 w-8 text-sky-600" />
                <span className="mt-2.5 text-xs font-semibold text-slate-800">
                  RFQ PDF / 스캔 이미지 / Excel 파일을 드롭하거나 클릭하세요
                </span>
                <span className="mt-1 text-[11px] text-slate-500">
                  PDF, PNG, JPG, XLSX · 최대 20MB · 동일 해시 재투입 시
                  SKIPPED_DUPLICATE
                </span>
              </button>
            </div>

            {/* Supplier Quote Dropzone */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <span className="rounded bg-indigo-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-indigo-700">
                    SUPPLIER_QUOTE
                  </span>
                  <h2 className="mt-1.5 text-sm font-bold text-slate-900">
                    Supplier Quote Inbox (공급업체 회신 자동 추출)
                  </h2>
                </div>
                <select
                  value={selectedCaseId}
                  onChange={(e) => setSelectedCaseId(e.target.value)}
                  className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-700"
                >
                  <option value="CASE-2026-001">CASE-2026-001</option>
                </select>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                회신 PDF 투입 → 품목별 단가(`unit_price`)·납기(`lead_time_days`)·
                원산지 추출 → 결정론적 공급업체 비교 매트릭스 자동 갱신
              </p>

              <button
                type="button"
                onClick={() => handleSimulatedDrop("SUPPLIER_QUOTE")}
                className="mt-4 flex w-full flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50/70 px-6 py-9 text-center transition hover:border-indigo-400 hover:bg-indigo-50/40"
              >
                <UploadCloud className="h-8 w-8 text-indigo-600" />
                <span className="mt-2.5 text-xs font-semibold text-slate-800">
                  공급업체 회신 견적서 PDF를 드롭하거나 클릭하세요
                </span>
                <span className="mt-1 text-[11px] text-slate-500">
                  원산지 불일치 자동 감지(`origin_mismatch_flag`) · Prompt
                  Injection 격리
                </span>
              </button>
            </div>
          </div>

          {/* Automation Jobs History Shell */}
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  자동화 작업 실행 이력 (Automation Jobs)
                </h3>
                <p className="text-[11px] text-slate-500">
                  상태: QUEUED · RUNNING · SUCCEEDED · SKIPPED_DUPLICATE · FAILED
                </p>
              </div>
              <RefreshCw className="h-4 w-4 text-slate-400" />
            </div>
            <div className="px-6 py-10 text-center text-xs text-slate-500">
              자동화 실행 이력이 아직 없습니다. STEP 8에서 `GET
              /api/v1/automation/jobs` 및 실패 건 재시도 버튼이 연결됩니다.
            </div>
          </div>
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="border-b border-slate-100 px-5 py-4">
            <h2 className="text-sm font-bold text-slate-900">
              업로드 문서 아카이브 & OCR 검토 대기열
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              OCR 신뢰도 70.00% 미만 문서(`is_uncertain = true`) 하이라이트 및
              담당자 검토 확정
            </p>
          </div>
          <div className="px-6 py-12 text-center text-xs text-slate-500">
            업로드된 문서가 없습니다. STEP 4에서 `GET /api/v1/documents` 및 OCR
            검토 드로어가 연결됩니다.
          </div>
        </div>
      )}
    </div>
  );
}
