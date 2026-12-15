"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Anchor,
  BookOpen,
  Bot,
  Briefcase,
  Database,
  Inbox,
  LayoutDashboard,
  X,
  Settings2,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  href: string;
  label: string;
  sublabel: string;
  icon: LucideIcon;
}

export const PRIMARY_NAV_ITEMS: NavItem[] = [
  {
    href: "/dashboard",
    label: "대시보드",
    sublabel: "견적·수주 현황",
    icon: LayoutDashboard,
  },
  {
    href: "/agent",
    label: "AI 업무처리",
    sublabel: "AI가 처리하고 담당자가 확인",
    icon: Bot,
  },
  {
    href: "/cases",
    label: "거래 건 관리",
    sublabel: "견적 요청부터 송장까지",
    icon: Briefcase,
  },
  {
    href: "/documents",
    label: "문서 · 자동 접수",
    sublabel: "문서 업로드·자동 접수",
    icon: Inbox,
  },
  {
    href: "/master-data",
    label: "기준 정보",
    sublabel: "고객사·품목·공급업체",
    icon: Database,
  },
  {
    href: "/knowledge",
    label: "AI 지식 검색",
    sublabel: "사내 규정·카탈로그 질의",
    icon: BookOpen,
  },
  {
    href: "/system",
    label: "시스템 · ERP 연동",
    sublabel: "ERP 연동·정책·사용자",
    icon: Settings2,
  },
];

interface SidebarProps {
  open: boolean;
  onClose: () => void;
}

export function Sidebar({ open, onClose }: SidebarProps) {
  const pathname = usePathname();

  return (
    <>
      {open && (
        <div
          className="fixed inset-0 z-30 bg-slate-900/50 lg:hidden"
          onClick={onClose}
          aria-hidden="true"
        />
      )}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-64 flex-col bg-[#0f172a] text-slate-200 shadow-lg transition-transform duration-200 lg:translate-x-0 ${
          open ? "translate-x-0" : "-translate-x-full"
        }`}
      >
      {/* Brand Header */}
      <div className="flex h-16 items-center gap-3 border-b border-slate-800 px-5">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400 ring-1 ring-sky-400/30">
          <Anchor className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <div className="truncate text-sm font-bold tracking-tight text-white">
            TradeFlow AI
          </div>
          <div className="truncate text-[11px] text-slate-400">
            해외영업 자동화
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="메뉴 닫기"
          className="ml-auto rounded-md p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white lg:hidden"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Primary 7 Navigation Items */}
      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        {PRIMARY_NAV_ITEMS.map((item) => {
          const isActive =
            pathname === item.href || pathname.startsWith(`${item.href}/`);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={onClose}
              aria-current={isActive ? "page" : undefined}
              className={`group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm transition ${
                isActive
                  ? "bg-sky-500/15 font-semibold text-white ring-1 ring-sky-400/30"
                  : "text-slate-300 hover:bg-slate-800/80 hover:text-white"
              }`}
            >
              <Icon
                className={`h-4 w-4 shrink-0 ${
                  isActive
                    ? "text-sky-400"
                    : "text-slate-400 group-hover:text-slate-200"
                }`}
              />
              <div className="min-w-0 flex-1">
                <div className="truncate leading-tight">{item.label}</div>
                <div className="truncate text-[10px] font-normal text-slate-400">
                  {item.sublabel}
                </div>
              </div>
            </Link>
          );
        })}
      </nav>

      {/* Portfolio Demo Notice */}
      <div className="border-t border-slate-800 p-3">
        <div className="rounded-lg bg-slate-800/70 px-3 py-2 text-[11px] leading-relaxed text-slate-400">
          <span className="font-semibold text-slate-200">포트폴리오 데모</span>
          <p className="mt-0.5">가상 선박 부품 무역 데이터 · 모의 ERP 연동</p>
        </div>
      </div>
      </aside>
    </>
  );
}
