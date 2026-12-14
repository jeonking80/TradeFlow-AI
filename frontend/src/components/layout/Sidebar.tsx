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
  LogOut,
  Settings2,
  type LucideIcon,
} from "lucide-react";

import { useAuth } from "@/lib/auth";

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
    sublabel: "Dashboard & KPI",
    icon: LayoutDashboard,
  },
  {
    href: "/agent",
    label: "AI 업무처리",
    sublabel: "Agent Console",
    icon: Bot,
  },
  {
    href: "/cases",
    label: "거래 건 관리",
    sublabel: "Trade Cases",
    icon: Briefcase,
  },
  {
    href: "/documents",
    label: "문서 & 자동화 인박스",
    sublabel: "OCR & RPA Inbox",
    icon: Inbox,
  },
  {
    href: "/master-data",
    label: "마스터 데이터",
    sublabel: "Customers & Parts",
    icon: Database,
  },
  {
    href: "/knowledge",
    label: "AI 지식검색",
    sublabel: "RAG Policy Search",
    icon: BookOpen,
  },
  {
    href: "/system",
    label: "시스템 & ERP 연동",
    sublabel: "ERP & Settings",
    icon: Settings2,
  },
];

export function Sidebar() {
  const pathname = usePathname();
  const { logout } = useAuth();

  return (
    <aside className="fixed inset-y-0 left-0 z-30 flex w-64 flex-col bg-[#0f172a] text-slate-200 shadow-lg">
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
            Marine B2B Trade Ops
          </div>
        </div>
      </div>

      {/* Primary 7 Navigation Items */}
      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        <div className="px-2 pb-2 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
          Core Workspace
        </div>
        {PRIMARY_NAV_ITEMS.map((item) => {
          const isActive =
            pathname === item.href || pathname.startsWith(`${item.href}/`);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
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

      {/* Portfolio Demo Notice & Logout */}
      <div className="border-t border-slate-800 p-3">
        <div className="mb-3 rounded-lg bg-slate-800/70 px-3 py-2 text-[11px] leading-relaxed text-slate-400">
          <span className="font-semibold text-slate-200">Portfolio Demo</span>
          <p className="mt-0.5">
            가상 선박부품 무역 데이터 기반 · Mock ERP 연동 환경
          </p>
        </div>
        <button
          type="button"
          onClick={() => void logout()}
          className="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-xs font-medium text-slate-300 transition hover:border-slate-600 hover:bg-slate-800 hover:text-white"
        >
          <LogOut className="h-3.5 w-3.5" />
          로그아웃
        </button>
      </div>
    </aside>
  );
}
