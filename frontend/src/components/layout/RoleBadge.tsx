"use client";

import { ShieldCheck, UserCheck } from "lucide-react";

import type { UserRole } from "@/lib/types";

interface RoleBadgeProps {
  role: UserRole;
}

export function RoleBadge({ role }: RoleBadgeProps) {
  const isManager = role === "MANAGER";
  return (
    <span
      className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-semibold tracking-wide ${
        isManager
          ? "border-indigo-200 bg-indigo-50 text-indigo-700"
          : "border-slate-200 bg-slate-100 text-slate-700"
      }`}
    >
      {isManager ? (
        <ShieldCheck className="h-3.5 w-3.5 text-indigo-600" />
      ) : (
        <UserCheck className="h-3.5 w-3.5 text-slate-500" />
      )}
      {isManager ? "부서장" : "담당자"}
    </span>
  );
}
