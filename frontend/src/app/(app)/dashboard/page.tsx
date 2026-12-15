"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  Bot,
  Briefcase,
  CheckCircle2,
  Clock,
  DollarSign,
  FileText,
  Inbox,
  Loader2,
  Percent,
  RefreshCw,
  TrendingUp,
} from "lucide-react";

import {
  formatDateTime,
  formatPercent,
  formatUsd,
} from "@/components/cases/helpers";
import { StatusBadge } from "@/components/common/StatusBadge";
import { ApiError, apiFetch } from "@/lib/api";
import type {
  AnalyticsSummaryResponse,
  MonthlyTrendItem,
  MonthlyTrendsResponse,
} from "@/lib/types";

function formatError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    return err.message || fallback;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

function formatMonthShort(ym: string): string {
  const parts = ym.split("-");
  if (parts.length === 2) {
    return `${parts[0].slice(2)}.${parts[1]}`;
  }
  return ym;
}

function formatMonthKo(ym: string): string {
  const parts = ym.split("-");
  if (parts.length === 2) {
    return `${parts[0]}년 ${Number(parts[1])}월`;
  }
  return ym;
}

function formatAxisUsd(value: number): string {
  if (value <= 0) return "$0";
  if (value >= 1_000_000) return `$${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) {
    const k = value / 1_000;
    return Number.isInteger(k) ? `$${k}K` : `$${k.toFixed(1)}K`;
  }
  return `$${Math.round(value)}`;
}

interface MonthlyBarChartProps {
  items: MonthlyTrendItem[];
  loading: boolean;
}

function MonthlyGroupedBarChart({ items, loading }: MonthlyBarChartProps) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  const chartStats = useMemo(() => {
    const parsed = items.map((item) => {
      const quoted = Number(item.quoted_amount) || 0;
      const ordered = Number(item.ordered_amount) || 0;
      return {
        item,
        quoted: Math.max(0, quoted),
        ordered: Math.max(0, ordered),
      };
    });
    const rawMax = parsed.reduce(
      (acc, cur) => Math.max(acc, cur.quoted, cur.ordered),
      0,
    );
    // Choose a clean upper bound so grid lines look crisp
    let niceMax = 1000;
    if (rawMax > 0) {
      const magnitude = Math.pow(10, Math.floor(Math.log10(rawMax)));
      const normalized = rawMax / magnitude;
      const step =
        normalized <= 1.2
          ? 1.2
          : normalized <= 2
            ? 2
            : normalized <= 4
              ? 4
              : normalized <= 6
                ? 6
                : normalized <= 8
                  ? 8
                  : 10;
      niceMax = step * magnitude;
    }
    return { parsed, niceMax };
  }, [items]);

  if (loading && items.length === 0) {
    return (
      <div className="flex h-64 flex-col items-center justify-center text-xs text-slate-500">
        <Loader2 className="h-5 w-5 animate-spin text-sky-600" />
        <p className="mt-2">월별 견적·수주 추이를 불러오는 중입니다...</p>
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className="flex h-64 flex-col items-center justify-center rounded-lg border border-dashed border-slate-200 bg-slate-50/70 text-xs text-slate-500">
        <TrendingUp className="h-6 w-6 text-slate-400" />
        <p className="mt-2 font-medium text-slate-600">
          집계된 월별 견적·수주 이력이 아직 없습니다.
        </p>
        <p className="mt-0.5 text-[11px] text-slate-400">
          견적서 발행 및 수주 확정 데이터가 쌓이면 최근 6개월 추이가 표시됩니다.
        </p>
      </div>
    );
  }

  const svgWidth = 640;
  const svgHeight = 250;
  const padLeft = 56;
  const padRight = 18;
  const padTop = 18;
  const padBottom = 36;
  const plotWidth = svgWidth - padLeft - padRight;
  const plotHeight = svgHeight - padTop - padBottom;

  const groupCount = chartStats.parsed.length;
  const groupWidth = plotWidth / Math.max(groupCount, 1);
  const barWidth = Math.min(26, Math.max(12, groupWidth * 0.28));
  const barGap = Math.max(4, barWidth * 0.25);

  const ticks = [0, 0.25, 0.5, 0.75, 1];
  const hovered =
    hoveredIdx !== null ? chartStats.parsed[hoveredIdx]?.item ?? null : null;

  return (
    <div className="relative">
      <div className="w-full overflow-x-auto">
        <svg
          viewBox={`0 0 ${svgWidth} ${svgHeight}`}
          className="h-64 w-full min-w-[460px] select-none"
          role="img"
          aria-label="월별 견적 금액 및 수주 금액 비교 막대 차트"
        >
          {/* Horizontal gridlines & Y-axis ticks */}
          {ticks.map((ratio) => {
            const y = padTop + plotHeight * (1 - ratio);
            const val = chartStats.niceMax * ratio;
            return (
              <g key={ratio}>
                <line
                  x1={padLeft}
                  y1={y}
                  x2={svgWidth - padRight}
                  y2={y}
                  stroke={ratio === 0 ? "#cbd5e1" : "#e2e8f0"}
                  strokeDasharray={ratio === 0 ? undefined : "3 3"}
                  strokeWidth={1}
                />
                <text
                  x={padLeft - 8}
                  y={y + 4}
                  textAnchor="end"
                  className="fill-slate-400 text-[10px] font-medium"
                >
                  {formatAxisUsd(val)}
                </text>
              </g>
            );
          })}

          {/* Grouped Bars */}
          {chartStats.parsed.map((entry, idx) => {
            const groupCenterX = padLeft + groupWidth * idx + groupWidth / 2;
            const quotedHeight =
              (entry.quoted / chartStats.niceMax) * plotHeight;
            const orderedHeight =
              (entry.ordered / chartStats.niceMax) * plotHeight;
            const quotedX = groupCenterX - barGap / 2 - barWidth;
            const orderedX = groupCenterX + barGap / 2;
            const quotedY = padTop + plotHeight - quotedHeight;
            const orderedY = padTop + plotHeight - orderedHeight;
            const isHovered = hoveredIdx === idx;

            return (
              <g
                key={entry.item.month}
                onMouseEnter={() => setHoveredIdx(idx)}
                onMouseLeave={() => setHoveredIdx(null)}
                className="cursor-pointer"
              >
                {/* Hover highlight column */}
                <rect
                  x={padLeft + groupWidth * idx + 4}
                  y={padTop}
                  width={Math.max(0, groupWidth - 8)}
                  height={plotHeight}
                  rx={6}
                  fill={isHovered ? "#f1f5f9" : "transparent"}
                />

                {/* Quoted Amount Bar */}
                <rect
                  x={quotedX}
                  y={entry.quoted > 0 ? Math.min(quotedY, padTop + plotHeight - 2) : padTop + plotHeight}
                  width={barWidth}
                  height={entry.quoted > 0 ? Math.max(2, quotedHeight) : 0}
                  rx={4}
                  fill={isHovered ? "#0284c7" : "#38bdf8"}
                />

                {/* Ordered Amount Bar */}
                <rect
                  x={orderedX}
                  y={entry.ordered > 0 ? Math.min(orderedY, padTop + plotHeight - 2) : padTop + plotHeight}
                  width={barWidth}
                  height={entry.ordered > 0 ? Math.max(2, orderedHeight) : 0}
                  rx={4}
                  fill={isHovered ? "#059669" : "#10b981"}
                />

                {/* Month label */}
                <text
                  x={groupCenterX}
                  y={svgHeight - 12}
                  textAnchor="middle"
                  className={`text-[11px] font-semibold ${
                    isHovered ? "fill-slate-900" : "fill-slate-500"
                  }`}
                >
                  {formatMonthShort(entry.item.month)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Interactive Tooltip Bar */}
      <div className="mt-2 min-h-[54px] rounded-lg border border-slate-200 bg-slate-50/80 px-4 py-2.5 text-xs">
        {hovered ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="font-bold text-slate-900">
              {formatMonthKo(hovered.month)}
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] tabular-nums">
              <span className="inline-flex items-center gap-1.5 text-slate-700">
                <span className="h-2.5 w-2.5 rounded-sm bg-sky-400" />
                견적:{" "}
                <strong className="font-mono text-slate-900">
                  {formatUsd(hovered.quoted_amount, "$0.00")}
                </strong>
                <span className="text-slate-500">
                  ({hovered.quoted_count}건)
                </span>
              </span>
              <span className="inline-flex items-center gap-1.5 text-slate-700">
                <span className="h-2.5 w-2.5 rounded-sm bg-emerald-500" />
                수주:{" "}
                <strong className="font-mono text-emerald-700">
                  {formatUsd(hovered.ordered_amount, "$0.00")}
                </strong>
                <span className="text-slate-500">
                  ({hovered.ordered_count}건)
                </span>
              </span>
              <span className="text-slate-600">
                종료:{" "}
                <strong className="font-mono text-slate-800">
                  {hovered.cancelled_count}건
                </strong>
              </span>
              <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-semibold text-indigo-700">
                수주율 {formatPercent(hovered.win_rate_percent, "0.00%")}
              </span>
            </div>
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
            <span>
              차트의 월별 막대에 마우스를 올리면 견적·수주 금액, 건수 및 수주율
              상세가 표시됩니다.
            </span>
            <div className="flex items-center gap-3">
              <span className="inline-flex items-center gap-1.5 font-medium text-slate-700">
                <span className="h-2.5 w-2.5 rounded-sm bg-sky-400" />
                견적 금액
              </span>
              <span className="inline-flex items-center gap-1.5 font-medium text-slate-700">
                <span className="h-2.5 w-2.5 rounded-sm bg-emerald-500" />
                수주 금액
              </span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export default function DashboardPage() {
  const [summary, setSummary] = useState<AnalyticsSummaryResponse | null>(null);
  const [trends, setTrends] = useState<MonthlyTrendsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastRefreshedAt, setLastRefreshedAt] = useState<string | null>(null);

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [summaryRes, trendsRes] = await Promise.all([
        apiFetch<AnalyticsSummaryResponse>("/api/v1/analytics/summary"),
        apiFetch<MonthlyTrendsResponse>(
          "/api/v1/analytics/monthly-trends?months=6",
        ),
      ]);
      setSummary(summaryRes);
      setTrends(trendsRes);
      setLastRefreshedAt(new Date().toISOString());
    } catch (err) {
      setError(
        formatError(err, "대시보드 분석 데이터를 불러오지 못했습니다."),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDashboard();
  }, [loadDashboard]);

  const kpiCards = [
    {
      label: "신규 견적 요청",
      sublabel: "누적 접수된 전체 RFQ",
      value: summary ? `${summary.new_rfq_count.toLocaleString("ko-KR")}건` : "-",
      meta: "전체 거래 건 보기",
      icon: FileText,
      accent: "text-sky-600 bg-sky-50 border-sky-100",
      href: "/cases",
    },
    {
      label: "승인 대기",
      sublabel: "견적 최종 검토 필요",
      value: summary
        ? `${summary.pending_approval_count.toLocaleString("ko-KR")}건`
        : "-",
      meta: "마진 15% 미만 시 부서장 승인 필수",
      icon: Clock,
      accent: "text-violet-600 bg-violet-50 border-violet-100",
      href: "/cases?status=QUOTATION_PENDING_APPROVAL",
    },
    {
      label: "자동 처리 완료",
      sublabel: "AI 업무처리 실행 완료",
      value: summary
        ? `${summary.auto_processed_count.toLocaleString("ko-KR")}건`
        : "-",
      meta: "AI 업무처리 콘솔 바로가기",
      icon: CheckCircle2,
      accent: "text-emerald-600 bg-emerald-50 border-emerald-100",
      href: "/agent",
    },
    {
      label: "수주 금액",
      sublabel: "수주 확정 · 송장 발행 합계",
      value: summary
        ? formatUsd(summary.ordered_or_invoiced_amount, "$0.00")
        : "-",
      meta: summary
        ? `누적 견적 합계 ${formatUsd(summary.quoted_total_amount, "$0.00")}`
        : "단일 통화 USD 기준",
      icon: DollarSign,
      accent: "text-indigo-600 bg-indigo-50 border-indigo-100",
      href: "/cases?status=ORDERED",
    },
  ];

  const actionQueue = summary?.action_required_cases ?? [];
  const recentActivities = summary?.recent_activities ?? [];

  return (
    <div className="space-y-6">
      {/* Header Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-base font-bold text-slate-900">
            해외영업 운영 현황 대시보드
          </h1>
          <p className="mt-0.5 text-xs text-slate-500">
            실시간 견적·수주 지표, 월별 추이 및 즉시 조치가 필요한 거래 건을
            한눈에 확인합니다.
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          {lastRefreshedAt && (
            <span className="text-[11px] text-slate-400 tabular-nums">
              최근 갱신: {formatDateTime(lastRefreshedAt)}
            </span>
          )}
          <button
            type="button"
            onClick={() => void loadDashboard()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-sm transition hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 text-slate-500 ${
                loading ? "animate-spin" : ""
              }`}
            />
            새로고침
          </button>
        </div>
      </div>

      {/* Error Banner */}
      {error && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void loadDashboard()}
            className="rounded-md bg-rose-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-rose-700"
          >
            다시 시도
          </button>
        </div>
      )}

      {/* Top 4 KPI Cards */}
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {kpiCards.map((card) => {
          const Icon = card.icon;
          return (
            <Link
              key={card.label}
              href={card.href}
              className="group rounded-xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-sky-300 hover:shadow"
            >
              <div className="flex items-start justify-between">
                <div>
                  <p className="text-xs font-semibold text-slate-600">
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
                {loading && !summary ? (
                  <span className="inline-block h-7 w-24 animate-pulse rounded bg-slate-100" />
                ) : (
                  card.value
                )}
              </div>
              <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500">
                <span className="truncate">{card.meta}</span>
                <ArrowRight className="h-3.5 w-3.5 shrink-0 text-slate-400 transition group-hover:translate-x-0.5 group-hover:text-sky-600" />
              </div>
            </Link>
          );
        })}
      </section>

      {/* Secondary KPI Strip */}
      <section className="grid grid-cols-1 gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:grid-cols-2 lg:grid-cols-4">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
            <TrendingUp className="h-4 w-4" />
          </div>
          <div>
            <div className="text-[11px] text-slate-500">수주율</div>
            <div className="text-sm font-bold text-slate-900 tabular-nums">
              {summary ? formatPercent(summary.win_rate_percent, "0.00%") : "-"}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-3 border-slate-100 sm:border-l sm:pl-4">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
            <Percent className="h-4 w-4" />
          </div>
          <div>
            <div className="text-[11px] text-slate-500">평균 매출총이익률</div>
            <div className="text-sm font-bold text-slate-900 tabular-nums">
              {summary
                ? formatPercent(summary.avg_gross_margin_rate, "0.00%")
                : "-"}{" "}
              <span className="text-[11px] font-normal text-slate-400">
                (기준 15.00% 이상)
              </span>
            </div>
          </div>
        </div>

        <Link
          href="/cases?status=NEEDS_CLARIFICATION"
          className="group flex items-center gap-3 border-slate-100 lg:border-l lg:pl-4"
        >
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-amber-50 text-amber-600">
            <AlertTriangle className="h-4 w-4" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[11px] text-slate-500 group-hover:text-amber-700">
              확인 필요
            </div>
            <div className="text-sm font-bold text-slate-900 tabular-nums">
              {summary
                ? `${summary.needs_clarification_count.toLocaleString("ko-KR")}건`
                : "-"}
            </div>
          </div>
          <ArrowRight className="h-3.5 w-3.5 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-amber-600" />
        </Link>

        <Link
          href="/cases?status=WAITING_SUPPLIER_QUOTES"
          className="group flex items-center gap-3 border-slate-100 sm:border-l sm:pl-4"
        >
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-50 text-sky-600">
            <Clock className="h-4 w-4" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[11px] text-slate-500 group-hover:text-sky-700">
              공급업체 회신 대기
            </div>
            <div className="text-sm font-bold text-slate-900 tabular-nums">
              {summary
                ? `${summary.waiting_supplier_quotes_count.toLocaleString("ko-KR")}건`
                : "-"}
            </div>
          </div>
          <ArrowRight className="h-3.5 w-3.5 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-sky-600" />
        </Link>
      </section>

      {/* Middle 2-Column: Monthly Chart (8col) + Action Required Queue (4col) */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left 8-col: Monthly Quoted vs Ordered Chart */}
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm lg:col-span-8">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                월별 견적·수주 현황 차트
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                최근 {trends?.months ?? 6}개월 기준 월별 견적 금액(USD) 대비
                수주 확정 금액 추이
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

          <div className="mt-5">
            <MonthlyGroupedBarChart
              items={trends?.items ?? []}
              loading={loading}
            />
          </div>
        </div>

        {/* Right 4-col: Immediate Action Required Queue */}
        <div className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-6 shadow-sm lg:col-span-4">
          <div>
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  즉시 조치 필요 큐
                </h2>
                <p className="mt-0.5 text-xs text-slate-500">
                  확인 요청 응답 및 견적 승인이 필요한 거래 건
                </p>
              </div>
              <span className="rounded-full bg-amber-50 px-2.5 py-0.5 font-mono text-[11px] font-bold text-amber-700">
                {actionQueue.length}건
              </span>
            </div>

            <div className="mt-4 space-y-2.5">
              {loading && !summary ? (
                <div className="flex flex-col items-center justify-center py-10 text-xs text-slate-400">
                  <Loader2 className="h-5 w-5 animate-spin text-sky-600" />
                  <p className="mt-2">조치 필요 항목을 조회 중...</p>
                </div>
              ) : actionQueue.length === 0 ? (
                <div className="rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-4 py-8 text-center">
                  <CheckCircle2 className="mx-auto h-6 w-6 text-emerald-500" />
                  <p className="mt-2 text-xs font-semibold text-slate-700">
                    즉시 조치가 필요한 거래 건이 없습니다
                  </p>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    확인 필요 또는 견적 승인 대기 건이 발생하면 이곳에 우선
                    표시됩니다.
                  </p>
                </div>
              ) : (
                actionQueue.slice(0, 5).map((item) => (
                  <Link
                    key={item.case_id}
                    href={`/cases/${item.case_id}`}
                    className="group block rounded-lg border border-slate-200 bg-slate-50/60 p-3 transition hover:border-sky-300 hover:bg-white"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-bold text-slate-900 group-hover:text-sky-700">
                        {item.case_no}
                      </span>
                      <StatusBadge status={item.case_status} />
                    </div>
                    <p className="mt-1.5 truncate text-xs font-medium text-slate-700">
                      {item.title}
                    </p>
                    <div className="mt-1 flex items-center justify-between text-[11px] text-slate-500">
                      <span className="truncate">
                        {item.customer_name || "고객사 미지정"}
                      </span>
                      <span className="shrink-0 tabular-nums text-slate-400">
                        {formatDateTime(item.updated_at)}
                      </span>
                    </div>
                  </Link>
                ))
              )}
            </div>
          </div>

          {/* Quick Links Footer */}
          <div className="mt-5 grid grid-cols-3 gap-2 border-t border-slate-100 pt-4">
            <Link
              href="/agent"
              className="flex flex-col items-center justify-center rounded-lg border border-sky-200 bg-sky-50/70 px-2 py-2.5 text-center transition hover:bg-sky-50"
            >
              <Bot className="h-4 w-4 text-sky-600" />
              <span className="mt-1 text-[11px] font-semibold text-slate-800">
                AI 콘솔
              </span>
            </Link>
            <Link
              href="/cases"
              className="flex flex-col items-center justify-center rounded-lg border border-slate-200 bg-white px-2 py-2.5 text-center transition hover:bg-slate-50"
            >
              <Briefcase className="h-4 w-4 text-slate-700" />
              <span className="mt-1 text-[11px] font-semibold text-slate-800">
                거래 건 관리
              </span>
            </Link>
            <Link
              href="/documents"
              className="flex flex-col items-center justify-center rounded-lg border border-slate-200 bg-white px-2 py-2.5 text-center transition hover:bg-slate-50"
            >
              <Inbox className="h-4 w-4 text-indigo-600" />
              <span className="mt-1 text-[11px] font-semibold text-slate-800">
                자동화 인박스
              </span>
            </Link>
          </div>
        </div>
      </section>

      {/* Bottom: Recent Activity Table */}
      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
          <div>
            <h2 className="text-sm font-bold text-slate-900">
              최근 업무처리 이력
            </h2>
            <p className="text-xs text-slate-500">
              최근 갱신된 거래 건 상태 및 작업 바로가기
            </p>
          </div>
          <Link
            href="/cases"
            className="inline-flex items-center gap-1 text-xs font-semibold text-sky-600 hover:text-sky-700"
          >
            거래 건 전체 목록
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        <div className="overflow-x-auto">
          <table className="whitespace-nowrap min-w-full divide-y divide-slate-200 text-left text-xs">
            <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
              <tr>
                <th className="px-6 py-3">거래 번호</th>
                <th className="px-4 py-3">거래 제목 / 고객사</th>
                <th className="px-4 py-3">현재 상태</th>
                <th className="px-4 py-3">최종 갱신 시각</th>
                <th className="px-6 py-3 text-right">이동</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {loading && !summary ? (
                <tr>
                  <td
                    colSpan={5}
                    className="px-6 py-10 text-center text-xs text-slate-500"
                  >
                    <Loader2 className="mx-auto mb-2 h-5 w-5 animate-spin text-sky-600" />
                    최근 업무처리 이력을 불러오는 중입니다...
                  </td>
                </tr>
              ) : recentActivities.length === 0 ? (
                <tr>
                  <td
                    colSpan={5}
                    className="px-6 py-10 text-center text-xs text-slate-500"
                  >
                    아직 등록된 거래 활동 이력이 없습니다.{" "}
                    <Link
                      href="/documents"
                      className="font-semibold text-sky-600 hover:underline"
                    >
                      문서 &amp; 자동화 인박스
                    </Link>
                    에서 고객 견적 요청서를 등록해 업무를 시작하세요.
                  </td>
                </tr>
              ) : (
                recentActivities.map((act) => (
                  <tr
                    key={`${act.case_id}-${act.updated_at}`}
                    className="transition hover:bg-slate-50/80"
                  >
                    <td className="whitespace-nowrap px-6 py-3.5 font-mono font-bold text-slate-900">
                      <Link
                        href={`/cases/${act.case_id}`}
                        className="hover:text-sky-700 hover:underline"
                      >
                        {act.case_no}
                      </Link>
                    </td>
                    <td className="px-4 py-3.5">
                      <div className="font-semibold text-slate-900">
                        {act.title}
                      </div>
                      <div className="mt-0.5 text-[11px] text-slate-500">
                        {act.customer_name || "고객사 미지정"}
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3.5">
                      <StatusBadge status={act.case_status} />
                    </td>
                    <td className="whitespace-nowrap px-4 py-3.5 font-mono text-[11px] text-slate-500 tabular-nums">
                      {formatDateTime(act.updated_at)}
                    </td>
                    <td className="whitespace-nowrap px-6 py-3.5 text-right">
                      <Link
                        href={`/cases/${act.case_id}`}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-700"
                      >
                        상세 보기
                        <ArrowRight className="h-3 w-3" />
                      </Link>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
