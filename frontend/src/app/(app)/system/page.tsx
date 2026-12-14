"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  Server,
  SlidersHorizontal,
  Users,
} from "lucide-react";

import { RoleBadge } from "@/components/layout/RoleBadge";
import { ApiError, apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type {
  CreateUserRequest,
  UpdateUserRequest,
  User,
  UserListResponse,
  UserRole,
} from "@/lib/types";

type SystemTab = "erp" | "settings" | "users";

const CANONICAL_SETTINGS = [
  {
    key: "default_markup_rate",
    label: "기본 마크업률 (%)",
    value: "25.00",
    description: "구매단가 대비 기본 판매가 마크업률",
  },
  {
    key: "min_gross_margin_rate",
    label: "최저 매출총이익률 (%)",
    value: "15.00",
    description: "미달 시 MANAGER 예외 승인 필수",
  },
  {
    key: "quotation_validity_days",
    label: "견적서 기본 유효기간 (일)",
    value: "30",
    description: "견적 발행일 기준 유효기간",
  },
  {
    key: "inspection_shipping_buffer_days",
    label: "검수·선적 준비 버퍼 (일)",
    value: "7",
    description: "공급업체 납기 + 내부 검수/선적 기간",
  },
  {
    key: "supplier_quote_due_days",
    label: "공급업체 회신 기본 기한 (일)",
    value: "5",
    description: "SRFQ 발송 후 기본 회신 대기 기한",
  },
  {
    key: "ocr_confidence_threshold",
    label: "OCR 신뢰도 경고 임계치 (%)",
    value: "70.00",
    description: "미만 시 불확실 필드 하이라이트 및 검토 요청",
  },
  {
    key: "rag_similarity_threshold",
    label: "RAG 유사도 임계치",
    value: "0.65",
    description: "코사인 유사도 미달 시 환각 차단 응답",
  },
  {
    key: "rag_top_k",
    label: "RAG 최대 검색 청크 수",
    value: "5",
    description: "pgvector 상위 검색 청크 개수",
  },
  {
    key: "agent_max_steps",
    label: "Agent 최대 도구 호출 스텝",
    value: "12",
    description: "단일 실행당 최대 스텝 가드레일",
  },
  {
    key: "new_customer_default_payment_terms",
    label: "신규 거래처 기본 결제 조건",
    value: "30% Advance, 70% Prior to Shipment",
    description: "DRAFT 신규 고객사 생성 시 서버 강제 적용",
  },
  {
    key: "supplier_comparison_policy",
    label: "공급업체 비교 정렬 정책",
    value: "TOTAL_COST_ASC_THEN_LEAD_TIME_ASC",
    description: "총액 최저 → 납기 최단 우선 추천",
  },
  {
    key: "gemini_model",
    label: "기본 Gemini LLM 모델",
    value: "gemini-3.5-flash-lite",
    description: "문서 추출 및 Agent 추론 기본 모델",
  },
];

export default function SystemPage() {
  const { user: currentUser, isManager } = useAuth();
  const [activeTab, setActiveTab] = useState<SystemTab>("erp");

  // Live Users & Roles state (MANAGER only)
  const [users, setUsers] = useState<User[]>([]);
  const [usersLoading, setUsersLoading] = useState(false);
  const [usersError, setUsersError] = useState<string | null>(null);
  const [usersSuccess, setUsersSuccess] = useState<string | null>(null);
  const [updatingUserId, setUpdatingUserId] = useState<number | null>(null);

  // Create user form state
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [newEmail, setNewEmail] = useState("");
  const [newFullName, setNewFullName] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<UserRole>("STAFF");
  const [creating, setCreating] = useState(false);

  const loadUsers = useCallback(async () => {
    if (!isManager) return;
    setUsersLoading(true);
    setUsersError(null);
    try {
      const data = await apiFetch<UserListResponse>("/api/v1/users");
      setUsers(data.items ?? []);
    } catch (err) {
      if (err instanceof ApiError) {
        setUsersError(`${err.code}: ${err.message}`);
      } else {
        setUsersError("사용자 목록을 불러오지 못했습니다.");
      }
    } finally {
      setUsersLoading(false);
    }
  }, [isManager]);

  useEffect(() => {
    if (activeTab === "users" && isManager) {
      void loadUsers();
    }
  }, [activeTab, isManager, loadUsers]);

  async function handleCreateUser(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!isManager) return;
    setCreating(true);
    setUsersError(null);
    setUsersSuccess(null);
    try {
      const payload: CreateUserRequest = {
        email: newEmail.trim(),
        full_name: newFullName.trim(),
        password: newPassword,
        role: newRole,
      };
      const created = await apiFetch<User>("/api/v1/users", {
        method: "POST",
        body: payload,
      });
      setUsers((prev) => [...prev, created]);
      setNewEmail("");
      setNewFullName("");
      setNewPassword("");
      setNewRole("STAFF");
      setShowCreateForm(false);
      setUsersSuccess(
        `신규 사용자 '${created.full_name}' (${created.role}) 계정이 생성되었습니다.`,
      );
    } catch (err) {
      if (err instanceof ApiError) {
        setUsersError(`${err.code}: ${err.message}`);
      } else {
        setUsersError("사용자 생성 중 오류가 발생했습니다.");
      }
    } finally {
      setCreating(false);
    }
  }

  async function handleUpdateUser(userId: number, patch: UpdateUserRequest) {
    if (!isManager) return;
    setUpdatingUserId(userId);
    setUsersError(null);
    setUsersSuccess(null);
    try {
      const updated = await apiFetch<User>(`/api/v1/users/${userId}`, {
        method: "PATCH",
        body: patch,
      });
      setUsers((prev) =>
        prev.map((item) => (item.id === userId ? updated : item)),
      );
      setUsersSuccess(
        `'${updated.full_name}' 계정이 업데이트되었습니다 (${updated.role} · ${
          updated.is_active ? "활성" : "비활성"
        }).`,
      );
    } catch (err) {
      if (err instanceof ApiError) {
        setUsersError(`${err.code}: ${err.message}`);
      } else {
        setUsersError("사용자 정보 수정 중 오류가 발생했습니다.");
      }
    } finally {
      setUpdatingUserId(null);
    }
  }

  return (
    <div className="space-y-5">
      {/* 3 Sub-Tabs */}
      <div className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
        <button
          type="button"
          onClick={() => setActiveTab("erp")}
          className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
            activeTab === "erp"
              ? "bg-[#0f172a] text-white"
              : "text-slate-600 hover:bg-slate-50"
          }`}
        >
          <Server className="h-3.5 w-3.5" />
          ERP Sync & Logs
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("settings")}
          className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
            activeTab === "settings"
              ? "bg-[#0f172a] text-white"
              : "text-slate-600 hover:bg-slate-50"
          }`}
        >
          <SlidersHorizontal className="h-3.5 w-3.5" />
          Settings & Policies
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("users")}
          className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
            activeTab === "users"
              ? "bg-[#0f172a] text-white"
              : "text-slate-600 hover:bg-slate-50"
          }`}
        >
          <Users className="h-3.5 w-3.5" />
          Users & Roles
          {!isManager && <Lock className="h-3 w-3 opacity-70" />}
        </button>
      </div>

      {/* Tab 1: ERP Sync & Logs */}
      {activeTab === "erp" && (
        <div className="space-y-5">
          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <div className="inline-flex items-center gap-1.5 rounded-full border border-sky-200 bg-sky-50 px-2.5 py-0.5 text-[11px] font-semibold text-sky-800">
                  Mock ERP Service (Port 8001)
                </div>
                <h2 className="mt-2 text-base font-bold text-slate-900">
                  독립 Mock ERP 연동 상태 및 마스터 동기화
                </h2>
                <p className="mt-1 text-xs text-slate-500">
                  실제 상용 ERP가 아닌 포트폴리오 시연용 독립 FastAPI + PostgreSQL
                  (`mock_erp`) 서비스와 `X-ERP-API-Key` 및 UUID `Idempotency-Key`
                  기반으로 통신합니다.
                </p>
              </div>
              <button
                type="button"
                disabled
                className="inline-flex cursor-not-allowed items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white opacity-60"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                마스터 데이터 즉시 동기화 (STEP 3)
              </button>
            </div>

            <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                <div className="text-xs font-bold text-slate-800">
                  장애·재시도 시뮬레이션 테스트 (STEP 8)
                </div>
                <p className="mt-1 text-xs text-slate-500">
                  `ERP_SIMULATION_ENABLED=true` 환경에서 다음 PO 등록 요청 1회에
                  503 장애를 주입하고, 동일 UUID `Idempotency-Key`로 중복 없이
                  복구되는 과정을 검증합니다.
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                <div className="text-xs font-bold text-slate-800">
                  동기화 / 발주 등록 감사 로그
                </div>
                <p className="mt-1 text-xs text-slate-500">
                  `PRODUCTS_SYNC`, `SUPPLIERS_SYNC`, `INVENTORY_CHECK`,
                  `PO_REGISTER`, `PRICE_HISTORY_UPDATE` 이력이 STEP 3·8에서
                  표시됩니다.
                </p>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Tab 2: Settings & Policies */}
      {activeTab === "settings" && (
        <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                중앙 무역·가격·AI 정책 설정 (12 Canonical Keys)
              </h2>
              <p className="text-xs text-slate-500">
                AI Agent는 본 설정값을 읽기 전용으로만 참조하며, 변경은
                `MANAGER` 권한으로만 가능합니다.
              </p>
            </div>
            <button
              type="button"
              disabled={!isManager}
              title={
                isManager
                  ? "STEP 5에서 PATCH /api/v1/settings 저장이 활성화됩니다"
                  : "MANAGER 권한이 필요합니다"
              }
              className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-semibold ${
                isManager
                  ? "bg-[#0f172a] text-white opacity-70"
                  : "cursor-not-allowed border border-slate-200 bg-slate-100 text-slate-400"
              }`}
            >
              {!isManager && <Lock className="h-3.5 w-3.5" />}
              설정 저장 {isManager ? "(STEP 5)" : "(읽기 전용)"}
            </button>
          </div>

          {!isManager && (
            <div className="mx-6 mt-4 flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-800">
              <Lock className="h-4 w-4 shrink-0 text-amber-600" />
              STAFF 계정은 정책 설정을 조회만 할 수 있습니다. 수정하려면 MANAGER
              권한이 필요합니다.
            </div>
          )}

          <div className="grid grid-cols-1 gap-4 p-6 md:grid-cols-2">
            {CANONICAL_SETTINGS.map((setting) => (
              <div
                key={setting.key}
                className="rounded-lg border border-slate-200 bg-slate-50/60 p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <label className="text-xs font-bold text-slate-800">
                    {setting.label}
                  </label>
                  <span className="font-mono text-[10px] text-slate-400">
                    {setting.key}
                  </span>
                </div>
                <input
                  type="text"
                  defaultValue={setting.value}
                  readOnly={!isManager}
                  disabled={!isManager}
                  className="mt-2 w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-900 disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-600"
                />
                <p className="mt-1.5 text-[11px] text-slate-500">
                  {setting.description}
                </p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Tab 3: Users & Roles (LIVE API WIRED for MANAGER) */}
      {activeTab === "users" && (
        <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                사용자 계정 및 역할 관리 (RBAC)
              </h2>
              <p className="text-xs text-slate-500">
                `GET / POST / PATCH /api/v1/users` 실시간 연동 (`MANAGER` 전용)
              </p>
            </div>
            {isManager && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => void loadUsers()}
                  disabled={usersLoading}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${usersLoading ? "animate-spin" : ""}`}
                  />
                  새로고침
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setShowCreateForm((prev) => !prev);
                    setUsersError(null);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                >
                  <Plus className="h-3.5 w-3.5" />
                  신규 사용자 추가
                </button>
              </div>
            )}
          </div>

          {!isManager ? (
            <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-full bg-slate-100 text-slate-500">
                <Lock className="h-5 w-5" />
              </div>
              <h3 className="mt-3 text-sm font-bold text-slate-900">
                MANAGER 권한이 필요합니다
              </h3>
              <p className="mt-1 max-w-md text-xs text-slate-500">
                사용자 목록 조회, 계정 생성 및 STAFF/MANAGER 역할 변경은 부서장
                (`MANAGER`) 계정에서만 접근할 수 있습니다.
              </p>
            </div>
          ) : (
            <div className="p-6">
              {usersError && (
                <div className="mb-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{usersError}</span>
                </div>
              )}

              {usersSuccess && (
                <div className="mb-4 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-700">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  <span>{usersSuccess}</span>
                </div>
              )}

              {/* Create User Form */}
              {showCreateForm && (
                <form
                  onSubmit={handleCreateUser}
                  className="mb-6 rounded-xl border border-slate-200 bg-slate-50 p-4"
                >
                  <div className="mb-3 text-xs font-bold text-slate-900">
                    신규 사용자 계정 생성
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600">
                        이메일
                      </label>
                      <input
                        type="email"
                        required
                        value={newEmail}
                        onChange={(e) => setNewEmail(e.target.value)}
                        placeholder="new.staff@tradeflow.local"
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600">
                        성명
                      </label>
                      <input
                        type="text"
                        required
                        value={newFullName}
                        onChange={(e) => setNewFullName(e.target.value)}
                        placeholder="Lee Jiwon"
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600">
                        초기 비밀번호 (8자 이상)
                      </label>
                      <input
                        type="password"
                        required
                        minLength={8}
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                        placeholder="••••••••"
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-slate-600">
                        역할 (Role)
                      </label>
                      <select
                        value={newRole}
                        onChange={(e) => setNewRole(e.target.value as UserRole)}
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      >
                        <option value="STAFF">STAFF</option>
                        <option value="MANAGER">MANAGER</option>
                      </select>
                    </div>
                  </div>
                  <div className="mt-3 flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setShowCreateForm(false)}
                      className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      취소
                    </button>
                    <button
                      type="submit"
                      disabled={creating}
                      className="inline-flex items-center gap-1.5 rounded-md bg-sky-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-sky-700 disabled:opacity-60"
                    >
                      {creating && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      계정 생성
                    </button>
                  </div>
                </form>
              )}

              {/* Users Table */}
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 font-semibold text-slate-600">
                    <tr>
                      <th className="px-4 py-3">ID</th>
                      <th className="px-4 py-3">성명</th>
                      <th className="px-4 py-3">이메일</th>
                      <th className="px-4 py-3">역할</th>
                      <th className="px-4 py-3">상태</th>
                      <th className="px-4 py-3 text-right">권한 / 상태 관리</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {usersLoading && users.length === 0 ? (
                      <tr>
                        <td
                          colSpan={6}
                          className="px-4 py-10 text-center text-slate-500"
                        >
                          <Loader2 className="mx-auto h-5 w-5 animate-spin text-sky-600" />
                          <p className="mt-2">사용자 목록을 불러오는 중...</p>
                        </td>
                      </tr>
                    ) : users.length === 0 ? (
                      <tr>
                        <td
                          colSpan={6}
                          className="px-4 py-10 text-center text-slate-500"
                        >
                          표시할 사용자가 없습니다.
                        </td>
                      </tr>
                    ) : (
                      users.map((item) => {
                        const isSelf = currentUser?.id === item.id;
                        const busy = updatingUserId === item.id;
                        const nextRole: UserRole =
                          item.role === "MANAGER" ? "STAFF" : "MANAGER";
                        return (
                          <tr key={item.id} className="hover:bg-slate-50/70">
                            <td className="px-4 py-3 font-mono text-slate-500">
                              #{item.id}
                            </td>
                            <td className="px-4 py-3 font-semibold text-slate-900">
                              {item.full_name}
                              {isSelf && (
                                <span className="ml-1.5 rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-medium text-sky-700">
                                  나
                                </span>
                              )}
                            </td>
                            <td className="px-4 py-3 text-slate-600">
                              {item.email}
                            </td>
                            <td className="px-4 py-3">
                              <RoleBadge role={item.role} />
                            </td>
                            <td className="px-4 py-3">
                              <span
                                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                                  item.is_active
                                    ? "bg-emerald-50 text-emerald-700"
                                    : "bg-zinc-100 text-zinc-500"
                                }`}
                              >
                                <span
                                  className={`h-1.5 w-1.5 rounded-full ${
                                    item.is_active
                                      ? "bg-emerald-500"
                                      : "bg-zinc-400"
                                  }`}
                                />
                                {item.is_active ? "활성" : "비활성"}
                              </span>
                            </td>
                            <td className="px-4 py-3 text-right">
                              <div className="inline-flex items-center gap-2">
                                <button
                                  type="button"
                                  disabled={busy || isSelf}
                                  title={
                                    isSelf
                                      ? "본인 계정의 역할은 변경할 수 없습니다"
                                      : `${nextRole} 역할로 전환`
                                  }
                                  onClick={() =>
                                    void handleUpdateUser(item.id, {
                                      role: nextRole,
                                    })
                                  }
                                  className="rounded border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                                >
                                  {nextRole}로 변경
                                </button>
                                <button
                                  type="button"
                                  disabled={busy || isSelf}
                                  title={
                                    isSelf
                                      ? "본인 계정은 비활성화할 수 없습니다"
                                      : item.is_active
                                        ? "계정 비활성화"
                                        : "계정 활성화"
                                  }
                                  onClick={() =>
                                    void handleUpdateUser(item.id, {
                                      is_active: !item.is_active,
                                    })
                                  }
                                  className={`rounded border px-2.5 py-1 text-[11px] font-medium disabled:cursor-not-allowed disabled:opacity-40 ${
                                    item.is_active
                                      ? "border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100"
                                      : "border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                                  }`}
                                >
                                  {item.is_active ? "비활성화" : "활성화"}
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
