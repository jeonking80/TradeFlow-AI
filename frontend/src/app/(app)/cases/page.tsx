"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, Briefcase, Search, Upload } from "lucide-react";

import { StatusBadge } from "@/components/common/StatusBadge";
import {
  CASE_STATUS_META,
  CASE_STATUS_ORDER,
  type CaseStatus,
} from "@/lib/types";

export default function CasesListPage() {
  const [activeStatus, setActiveStatus] = useState<CaseStatus | "ALL">("ALL");
  const [query, setQuery] = useState("");

  return (
    <div className="space-y-5">
      {/* Header Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative w-full max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Case No, 고객사명 또는 품목번호 검색..."
            className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20"
          />
        </div>
        <div className="flex items-center gap-2">
          <Link
            href="/documents"
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800"
          >
            <Upload className="h-3.5 w-3.5" />
            + RFQ 문서 업로드
          </Link>
        </div>
      </div>

      {/* 8-Status Filter Chips */}
      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white p-3 shadow-sm">
        <button
          type="button"
          onClick={() => setActiveStatus("ALL")}
          className={`rounded-full border px-3 py-1 text-xs font-semibold transition ${
            activeStatus === "ALL"
              ? "border-[#0f172a] bg-[#0f172a] text-white"
              : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
          }`}
        >
          전체 (ALL)
        </button>
        {CASE_STATUS_ORDER.map((status) => {
          const meta = CASE_STATUS_META[status];
          const selected = activeStatus === status;
          return (
            <button
              key={status}
              type="button"
              onClick={() => setActiveStatus(status)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition ${
                selected
                  ? "border-sky-600 bg-sky-50 text-sky-800 ring-1 ring-sky-600/20"
                  : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
              }`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
              <span>{meta.labelKo}</span>
              <span className="font-mono text-[10px] opacity-70">{status}</span>
            </button>
          );
        })}
      </div>

      {/* Cases Table Shell */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50 font-semibold text-slate-600">
              <tr>
                <th className="px-4 py-3">Case No</th>
                <th className="px-4 py-3">고객사</th>
                <th className="px-4 py-3">품목 요약</th>
                <th className="px-4 py-3">인코텀즈</th>
                <th className="px-4 py-3">현재 상태</th>
                <th className="px-4 py-3 text-right">견적 금액 (USD)</th>
                <th className="px-4 py-3 text-right">마진율</th>
                <th className="px-4 py-3 text-right">상세</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              <tr>
                <td colSpan={8} className="px-6 py-12 text-center">
                  <div className="mx-auto flex max-w-md flex-col items-center">
                    <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-slate-100 text-slate-400">
                      <Briefcase className="h-5 w-5" />
                    </div>
                    <p className="mt-3 text-sm font-semibold text-slate-800">
                      등록된 거래 건이 없습니다
                      {activeStatus !== "ALL" && (
                        <span className="ml-2">
                          <StatusBadge status={activeStatus} />
                        </span>
                      )}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">
                      STEP 4~5에서 `GET /api/v1/cases` API가 연결되며, RFQ 문서
                      업로드 시 거래 건이 자동 생성됩니다.
                    </p>
                    <Link
                      href="/cases/1"
                      className="mt-4 inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3.5 py-2 text-xs font-semibold text-sky-700 transition hover:bg-sky-100"
                    >
                      5-탭 거래 건 상세 워크스페이스 미리보기 (/cases/1)
                      <ArrowRight className="h-3.5 w-3.5" />
                    </Link>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
