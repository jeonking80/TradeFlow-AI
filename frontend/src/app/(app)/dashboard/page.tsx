"use client";

import Link from "next/link";
import {
  ArrowRight,
  Bot,
  Briefcase,
  CheckCircle2,
  Clock,
  DollarSign,
  FileText,
  Sparkles,
  TrendingUp,
} from "lucide-react";

import { StatusBadge } from "@/components/common/StatusBadge";
import { CASE_STATUS_META, CASE_STATUS_ORDER } from "@/lib/types";

const KPI_CARDS = [
  {
    label: "신규 견적 요청",
    sublabel: "New RFQs",
    value: "0건",
    meta: "STEP 8 Analytics API 연동 예정",
    icon: FileText,
    accent: "text-sky-600 bg-sky-50 border-sky-100",
    href: "/cases?status=RECEIVED",
  },
  {
    label: "견적 승인 대기",
    sublabel: "Pending Approval",
    value: "0건",
    meta: "마진 15% 미만 시 MANAGER 필수",
    icon: Clock,
    accent: "text-violet-600 bg-violet-50 border-violet-100",
    href: "/cases?status=QUOTATION_PENDING_APPROVAL",
  },
  {
    label: "자동 처리 완료",
    sublabel: "AI Auto-Processed",
    value: "0건",
    meta: "12종 허용 도구 기반 처리 건수",
    icon: CheckCircle2,
    accent: "text-emerald-600 bg-emerald-50 border-emerald-100",
    href: "/agent",
  },
  {
    label: "수주 금액 (USD)",
    sublabel: "Ordered & Invoiced",
    value: "$0.00",
    meta: "단일 통화 USD · Decimal 정밀도",
    icon: DollarSign,
    accent: "text-indigo-600 bg-indigo-50 border-indigo-100",
    href: "/cases?status=ORDERED",
  },
];

export default function DashboardPage() {
  return (
    <div className="space-y-6">
      {/* Top 4 KPI Cards */}
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {KPI_CARDS.map((card) => {
          const Icon = card.icon;
          return (
            <Link
              key={card.label}
              href={card.href}
              className="group rounded-xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-sky-300 hover:shadow"
            >
              <div className="flex items-start justify-between">
                <div>
                  <p className="text-xs font-semibold text-slate-500">
                    {card.label}
                  </p>
                  <p className="mt-0.5 text-[11px] text-slate-400">
                    {card.sublabel}
                  </p>
                </div>
                <div
                  className={`flex h-9 w-9 items-center justify-center rounded-lg border ${card.accent}`}
                >
                  <Icon className="h-4 w-4" />
                </div>
              </div>
              <div className="mt-4 text-2xl font-bold tracking-tight text-slate-900 tabular-nums">
                {card.value}
              </div>
              <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500">
                <span>{card.meta}</span>
                <ArrowRight className="h-3.5 w-3.5 text-slate-400 transition group-hover:translate-x-0.5 group-hover:text-sky-600" />
              </div>
            </Link>
          );
        })}
      </section>

      {/* Secondary Ratio Bar */}
      <section className="grid grid-cols-1 gap-4 rounded-xl border border-slate-200 bg-white p-4 sm:grid-cols-3">
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-100 text-slate-600">
            <TrendingUp className="h-4 w-4" />
          </div>
          <div>
            <div className="text-[11px] text-slate-500">수주율 (Win Rate)</div>
            <div className="text-sm font-bold text-slate-900 tabular-nums">
              0.00%
            </div>
          </div>
        </div>
        <div className="flex items-center gap-3 border-slate-100 sm:border-l sm:pl-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-100 text-slate-600">
            <DollarSign className="h-4 w-4" />
          </div>
          <div>
            <div className="text-[11px] text-slate-500">
              평균 매출총이익률 (Avg Gross Margin)
            </div>
            <div className="text-sm font-bold text-slate-900 tabular-nums">
              20.00%{" "}
              <span className="text-[11px] font-normal text-slate-400">
                (기준 ≥ 15.00%)
              </span>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-3 border-slate-100 sm:border-l sm:pl-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-50 text-amber-600">
            <Clock className="h-4 w-4" />
          </div>
          <div>
            <div className="text-[11px] text-slate-500">
              담당자 확인 필요 (Needs Clarification)
            </div>
            <div className="text-sm font-bold text-slate-900 tabular-nums">
              0건
            </div>
          </div>
        </div>
      </section>

      {/* 8-Stage Workflow Pipeline & Quick Actions */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm lg:col-span-8">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                거래 건 워크플로우 파이프라인 (8단계 상태 머신)
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                RFQ 접수부터 공급업체 비교·견적 승인·수주 확정·상업송장 발행까지
              </p>
            </div>
            <Link
              href="/cases"
              className="inline-flex items-center gap-1 text-xs font-semibold text-sky-600 hover:text-sky-700"
            >
              전체 거래 건 보기
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {CASE_STATUS_ORDER.map((status) => {
              const meta = CASE_STATUS_META[status];
              return (
                <Link
                  key={status}
                  href={`/cases?status=${status}`}
                  className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 transition hover:border-sky-300 hover:bg-white"
                >
                  <StatusBadge status={status} />
                  <div className="mt-3 text-xl font-bold text-slate-900 tabular-nums">
                    0
                  </div>
                  <div className="mt-0.5 truncate text-[11px] text-slate-500">
                    {meta.labelEn}
                  </div>
                </Link>
              );
            })}
          </div>
        </div>

        {/* Quick Actions Panel */}
        <div className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-6 shadow-sm lg:col-span-4">
          <div>
            <h2 className="text-sm font-bold text-slate-900">빠른 업무 시작</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              AI 업무처리 콘솔 또는 거래 건 워크스페이스로 바로 이동합니다.
            </p>
            <div className="mt-4 space-y-2.5">
              <Link
                href="/agent"
                className="flex items-center justify-between rounded-lg border border-sky-200 bg-sky-50/70 p-3.5 transition hover:bg-sky-50"
              >
                <div className="flex items-center gap-3">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-600 text-white">
                    <Bot className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-xs font-bold text-slate-900">
                      AI 업무처리 콘솔
                    </div>
                    <div className="text-[11px] text-slate-500">
                      자연어로 RFQ 분석·재고 확인 실행
                    </div>
                  </div>
                </div>
                <ArrowRight className="h-4 w-4 text-sky-600" />
              </Link>

              <Link
                href="/cases"
                className="flex items-center justify-between rounded-lg border border-slate-200 bg-white p-3.5 transition hover:border-slate-300 hover:bg-slate-50"
              >
                <div className="flex items-center gap-3">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900 text-white">
                    <Briefcase className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-xs font-bold text-slate-900">
                      거래 건 관리
                    </div>
                    <div className="text-[11px] text-slate-500">
                      견적 승인 · 수주 확정 · PO/송장 발행
                    </div>
                  </div>
                </div>
                <ArrowRight className="h-4 w-4 text-slate-400" />
              </Link>

              <Link
                href="/documents"
                className="flex items-center justify-between rounded-lg border border-slate-200 bg-white p-3.5 transition hover:border-slate-300 hover:bg-slate-50"
              >
                <div className="flex items-center gap-3">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white">
                    <Sparkles className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-xs font-bold text-slate-900">
                      자동화 인박스 (RPA)
                    </div>
                    <div className="text-[11px] text-slate-500">
                      RFQ/공급업체 회신 PDF 드롭 시뮬레이터
                    </div>
                  </div>
                </div>
                <ArrowRight className="h-4 w-4 text-slate-400" />
              </Link>
            </div>
          </div>

          <div className="mt-4 rounded-lg bg-slate-50 px-3 py-2.5 text-[11px] text-slate-500">
            STEP 2 앱 셸 구성 완료 · STEP 5~8에서 실시간 KPI/월별 차트 API가
            연결됩니다.
          </div>
        </div>
      </section>

      {/* Recent Activity Shell */}
      <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
          <div>
            <h2 className="text-sm font-bold text-slate-900">
              최근 AI 업무처리 이력
            </h2>
            <p className="text-xs text-slate-500">
              거래 건별 최신 상태 및 AI Agent 실행 로그 요약
            </p>
          </div>
          <Link
            href="/cases/1"
            className="text-xs font-medium text-sky-600 hover:underline"
          >
            샘플 워크스페이스 미리보기 →
          </Link>
        </div>
        <div className="px-6 py-10 text-center text-xs text-slate-500">
          아직 처리된 거래 건이 없습니다. STEP 4~6 문서 업로드 및 Agent 연동 후
          실시간 활동 이력이 표시됩니다.
        </div>
      </section>
    </div>
  );
}
