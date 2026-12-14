"use client";

import { useState } from "react";
import {
  Building2,
  Database,
  Factory,
  Lock,
  Package,
  RefreshCw,
} from "lucide-react";

import { useAuth } from "@/lib/auth";

type MasterTab = "customers" | "products" | "suppliers";

export default function MasterDataPage() {
  const { isManager } = useAuth();
  const [activeTab, setActiveTab] = useState<MasterTab>("customers");

  return (
    <div className="space-y-5">
      {/* Tabs & Source of Truth Banner */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setActiveTab("customers")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "customers"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Building2 className="h-3.5 w-3.5" />
            Customers (해외 고객사)
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("products")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "products"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Package className="h-3.5 w-3.5" />
            Products & Inventory
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("suppliers")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "suppliers"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Factory className="h-3.5 w-3.5" />
            Suppliers (공급업체)
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-[11px]">
          <span className="inline-flex items-center gap-1 rounded-full border border-sky-200 bg-sky-50 px-2.5 py-1 font-medium text-sky-800">
            <Database className="h-3 w-3" />
            ERP 원본: 품목 기본·재고·공급업체·단가
          </span>
          <span className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-1 font-medium text-indigo-800">
            TradeFlow 원본: 고객사·HS코드·원산지
          </span>
        </div>
      </div>

      {/* Tab Content */}
      <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
        {activeTab === "customers" && (
          <div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  해외 고객사 마스터 (SoT: TradeFlow AI DB)
                </h2>
                <p className="text-xs text-slate-500">
                  AI Agent가 생성한 `DRAFT` 신규 고객사는 `MANAGER` 승인 후
                  `ACTIVE`로 전환됩니다.
                </p>
              </div>
              <button
                type="button"
                disabled={!isManager}
                title={
                  isManager
                    ? "STEP 3에서 DRAFT 고객사 승인 API가 연결됩니다"
                    : "MANAGER 권한이 필요합니다"
                }
                className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                  isManager
                    ? "bg-indigo-600 text-white opacity-70"
                    : "cursor-not-allowed border border-slate-200 bg-slate-100 text-slate-400"
                }`}
              >
                {!isManager && <Lock className="h-3.5 w-3.5" />}
                DRAFT 고객사 승인 (MANAGER)
              </button>
            </div>
            <div className="px-6 py-12 text-center text-xs text-slate-500">
              STEP 3에서 `GET /api/v1/customers` CRUD 및 `POST
              /api/v1/customers/&#123;id&#125;/approve`가 연결됩니다.
            </div>
          </div>
        )}

        {activeTab === "products" && (
          <div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  품목 마스터 · 무역 메타(HS/원산지) · 실시간 ERP 재고
                </h2>
                <p className="text-xs text-slate-500">
                  `unit` 및 가용재고는 Mock ERP 원본(읽기 전용)이며, `hs_code`와
                  `origin_country`는 TradeFlow DB에 보존됩니다.
                </p>
              </div>
              <button
                type="button"
                disabled
                className="inline-flex cursor-not-allowed items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs font-semibold text-slate-500"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                ERP 마스터 동기화 (STEP 3)
              </button>
            </div>
            <div className="px-6 py-12 text-center text-xs text-slate-500">
              STEP 3에서 Mock ERP 동기화(`HP-200`, `BV-150`, `HP-200A-KIT`,
              `SG-300`, `MP-900`) 및 실시간 재고 조회가 연결됩니다.
            </div>
          </div>
        )}

        {activeTab === "suppliers" && (
          <div>
            <div className="border-b border-slate-100 px-6 py-4">
              <h2 className="text-sm font-bold text-slate-900">
                등록 공급업체 및 구매단가 이력 (SoT: Mock ERP)
              </h2>
              <p className="text-xs text-slate-500">
                `SUP-001 (Demo Parts Supplier)`, `SUP-002 (Sample Marine Supply)`
                품목 매핑 및 리드타임(일) 정보
              </p>
            </div>
            <div className="px-6 py-12 text-center text-xs text-slate-500">
              STEP 3에서 Mock ERP `/erp/v1/suppliers` 및 `/erp/v1/purchase-prices`
              조회 API가 연결됩니다.
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
