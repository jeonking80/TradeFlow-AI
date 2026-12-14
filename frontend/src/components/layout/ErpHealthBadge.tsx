"use client";

import { useCallback, useEffect, useState } from "react";
import { Activity, AlertTriangle, RefreshCw } from "lucide-react";

import { apiFetch } from "@/lib/api";
import type { HealthResponse } from "@/lib/types";

type ErpConnectionState = "checking" | "connected" | "degraded";

function resolveErpState(data: HealthResponse): ErpConnectionState {
  const erpField =
    data.erp ??
    data.mock_erp ??
    data.erp_status ??
    (data.dependencies?.erp as string | { status?: string } | undefined) ??
    (data.dependencies?.mock_erp as string | { status?: string } | undefined);

  if (typeof erpField === "string") {
    const normalized = erpField.toLowerCase();
    if (["ok", "connected", "healthy", "up"].includes(normalized)) {
      return "connected";
    }
    return "degraded";
  }

  if (erpField && typeof erpField === "object") {
    const normalized = String(erpField.status || "").toLowerCase();
    if (["ok", "connected", "healthy", "up"].includes(normalized)) {
      return "connected";
    }
    return "degraded";
  }

  const topStatus = String(data.status || "").toLowerCase();
  return topStatus === "ok" || topStatus === "healthy"
    ? "connected"
    : "degraded";
}

export function ErpHealthBadge() {
  const [state, setState] = useState<ErpConnectionState>("checking");
  const [latencyMs, setLatencyMs] = useState<number | null>(null);

  const checkHealth = useCallback(async () => {
    const started = performance.now();
    try {
      const data = await apiFetch<HealthResponse>("/api/v1/health", {
        skipAuth: true,
        skipAuthRedirect: true,
      });
      setLatencyMs(Math.round(performance.now() - started));
      setState(resolveErpState(data));
    } catch {
      setLatencyMs(null);
      setState("degraded");
    }
  }, []);

  useEffect(() => {
    void checkHealth();
    const timer = window.setInterval(() => {
      void checkHealth();
    }, 30_000);
    return () => window.clearInterval(timer);
  }, [checkHealth]);

  const badgeStyle =
    state === "connected"
      ? "border-emerald-200 bg-emerald-50 text-emerald-700"
      : state === "degraded"
        ? "border-amber-200 bg-amber-50 text-amber-800"
        : "border-slate-200 bg-slate-50 text-slate-600";

  const label =
    state === "connected"
      ? "ERP: Connected"
      : state === "degraded"
        ? "ERP: Degraded"
        : "ERP: Checking";

  return (
    <button
      type="button"
      onClick={() => void checkHealth()}
      title={
        latencyMs !== null
          ? `Mock ERP healthcheck (${latencyMs}ms) — 클릭하여 새로고침`
          : "Mock ERP 연결 상태 다시 확인"
      }
      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition hover:opacity-90 ${badgeStyle}`}
    >
      {state === "connected" ? (
        <span className="h-2 w-2 rounded-full bg-emerald-500" />
      ) : state === "degraded" ? (
        <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
      ) : (
        <RefreshCw className="h-3 w-3 animate-spin text-slate-500" />
      )}
      <span>{label}</span>
      {state === "connected" && latencyMs !== null && (
        <span className="hidden items-center gap-0.5 text-[11px] opacity-75 sm:inline-flex">
          <Activity className="h-3 w-3" />
          {latencyMs}ms
        </span>
      )}
    </button>
  );
}
