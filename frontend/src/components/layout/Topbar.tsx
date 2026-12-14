"use client";

import { usePathname } from "next/navigation";
import { LogOut } from "lucide-react";

import { useAuth } from "@/lib/auth";
import { ErpHealthBadge } from "./ErpHealthBadge";
import { RoleBadge } from "./RoleBadge";

const PAGE_TITLES: Array<{ match: string; title: string; subtitle: string }> = [
  {
    match: "/dashboard",
    title: "대시보드",
    subtitle: "견적·수주 KPI 및 AI 업무처리 현황",
  },
  {
    match: "/agent",
    title: "AI 업무처리",
    subtitle: "허용 도구(12종) 기반 Agent 실행 및 담당자 확인 콘솔",
  },
  {
    match: "/cases/",
    title: "거래 건 상세 워크스페이스",
    subtitle: "OCR 검토 · 공급업체 비교 · 견적 승인 · 발주 및 상업송장",
  },
  {
    match: "/cases",
    title: "거래 건 관리",
    subtitle: "8단계 상태 기반 RFQ · 견적 · 수주 · 송장 통합 관리",
  },
  {
    match: "/documents",
    title: "문서 & 자동화 인박스",
    subtitle: "문서 업로드·OCR 검토 및 RPA Dropzone 시뮬레이터",
  },
  {
    match: "/master-data",
    title: "마스터 데이터",
    subtitle: "해외 고객사 · 품목 무역 메타(HS/원산지) · ERP 재고/공급업체",
  },
  {
    match: "/knowledge",
    title: "AI 지식검색",
    subtitle: "pgvector 기반 사내 규정·카탈로그 RAG 질의응답",
  },
  {
    match: "/system",
    title: "시스템 & ERP 연동",
    subtitle: "Mock ERP 동기화 로그 · 정책 설정 · 사용자 권한 관리",
  },
];

function resolvePageMeta(pathname: string) {
  for (const item of PAGE_TITLES) {
    if (
      item.match.endsWith("/")
        ? pathname.startsWith(item.match)
        : pathname === item.match
    ) {
      return item;
    }
  }
  return {
    title: "TradeFlow AI",
    subtitle: "Marine Spare Parts B2B Trade Operations",
  };
}

export function Topbar() {
  const pathname = usePathname();
  const { user, logout } = useAuth();
  const meta = resolvePageMeta(pathname);

  return (
    <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-slate-200 bg-white/95 px-6 backdrop-blur">
      <div className="min-w-0">
        <h1 className="truncate text-lg font-bold tracking-tight text-slate-900">
          {meta.title}
        </h1>
        <p className="hidden truncate text-xs text-slate-500 sm:block">
          {meta.subtitle}
        </p>
      </div>

      <div className="flex items-center gap-3">
        <ErpHealthBadge />
        {user && (
          <div className="flex items-center gap-2.5 border-l border-slate-200 pl-3">
            <div className="hidden text-right sm:block">
              <div className="text-xs font-semibold text-slate-900">
                {user.full_name}
              </div>
              <div className="text-[11px] text-slate-500">{user.email}</div>
            </div>
            <RoleBadge role={user.role} />
            <button
              type="button"
              onClick={() => void logout()}
              title="로그아웃"
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden md:inline">로그아웃</span>
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
