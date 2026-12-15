"use client";

import { usePathname } from "next/navigation";
import { LogOut, Menu } from "lucide-react";

import { useAuth } from "@/lib/auth";
import { ErpHealthBadge } from "./ErpHealthBadge";
import { RoleBadge } from "./RoleBadge";

const PAGE_TITLES: Array<{ match: string; title: string; subtitle: string }> = [
  {
    match: "/dashboard",
    title: "대시보드",
    subtitle: "견적·수주 지표와 AI 업무처리 현황",
  },
  {
    match: "/agent",
    title: "AI 업무처리",
    subtitle: "AI가 단계별로 처리하고, 중요한 결정은 담당자가 확인합니다",
  },
  {
    match: "/cases/",
    title: "거래 건 상세",
    subtitle: "요청 확인 · 공급업체 비교 · 견적 승인 · 발주와 송장",
  },
  {
    match: "/cases",
    title: "거래 건 관리",
    subtitle: "견적 요청부터 수주, 송장까지 한곳에서 관리합니다",
  },
  {
    match: "/documents",
    title: "문서 · 자동 접수",
    subtitle: "문서를 올리면 AI가 내용을 읽고, 담당자가 확인합니다",
  },
  {
    match: "/master-data",
    title: "기준 정보",
    subtitle: "고객사 · 품목(HS 코드·원산지) · ERP 재고와 공급업체",
  },
  {
    match: "/knowledge",
    title: "AI 지식 검색",
    subtitle: "사내 규정과 카탈로그에서 근거를 찾아 답합니다",
  },
  {
    match: "/system",
    title: "시스템 · ERP 연동",
    subtitle: "ERP 연동 기록 · 정책 설정 · 사용자 권한",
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
    subtitle: "선박 부품 해외영업 자동화",
  };
}

export function Topbar({ onOpenNav }: { onOpenNav: () => void }) {
  const pathname = usePathname();
  const { user, logout } = useAuth();
  const meta = resolvePageMeta(pathname);

  return (
    <header className="sticky top-0 z-20 flex h-16 items-center justify-between border-b border-slate-200 bg-white/95 px-4 backdrop-blur sm:px-6">
      <button
        type="button"
        onClick={onOpenNav}
        aria-label="메뉴 열기"
        className="mr-3 rounded-md border border-slate-200 p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
      >
        <Menu className="h-4 w-4" />
      </button>
      <div className="min-w-0 flex-1">
        <h1 className="truncate text-lg font-bold tracking-tight text-slate-900">
          {meta.title}
        </h1>
        <p className="hidden truncate text-xs text-slate-500 md:block">
          {meta.subtitle}
        </p>
      </div>

      <div className="flex shrink-0 items-center gap-2 sm:gap-3">
        <ErpHealthBadge />
        {user && (
          <div className="flex items-center gap-2.5 border-l border-slate-200 pl-3">
            <div className="hidden text-right xl:block">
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
