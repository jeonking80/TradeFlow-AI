"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Lock,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Users,
  Zap,
} from "lucide-react";

import { RoleBadge } from "@/components/layout/RoleBadge";
import { ApiError, apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type {
  CreateUserRequest,
  ErpFaultRuleItem,
  ErpFaultSimulationRequest,
  ErpFaultSimulationStatus,
  ErpHealthDetail,
  ErpSyncLogItem,
  ErpSyncLogListResponse,
  ErpSyncLogRetryResponse,
  ErpSyncMasterResponse,
  ErpSyncStatus,
  ErpSyncType,
  SystemSettings,
  UpdateUserRequest,
  User,
  UserListResponse,
  UserRole,
} from "@/lib/types";

type SystemTab = "erp" | "settings" | "users";
type SyncTypeFilter = "ALL" | ErpSyncType;
type SyncStatusFilter = "ALL" | ErpSyncStatus;

type SettingKey = Exclude<keyof SystemSettings, "updated_at">;

interface SettingMeta {
  key: SettingKey;
  label: string;
  inputType: "decimal" | "integer" | "text";
  defaultValue: string;
  description: string;
  badge?: string;
}

const CANONICAL_SETTINGS: SettingMeta[] = [
  {
    key: "default_markup_rate",
    label: "기본 마크업률 (%)",
    inputType: "decimal",
    defaultValue: "25.00",
    description: "구매단가 대비 기본 판매가 마크업률 (단일 기준)",
  },
  {
    key: "min_gross_margin_rate",
    label: "최저 매출총이익률 (%)",
    inputType: "decimal",
    defaultValue: "15.00",
    description: "기준 미달 시 부서장 예외 승인 필수",
  },
  {
    key: "quotation_validity_days",
    label: "견적서 기본 유효기간 (일)",
    inputType: "integer",
    defaultValue: "30",
    description: "견적 발행일 기준 기본 유효기간",
  },
  {
    key: "inspection_shipping_buffer_days",
    label: "검수·선적 준비 버퍼 (일)",
    inputType: "integer",
    defaultValue: "7",
    description: "공급업체 납기 외 내부 검수 및 선적 준비 기간",
  },
  {
    key: "supplier_quote_due_days",
    label: "공급업체 회신 기본 기한 (일)",
    inputType: "integer",
    defaultValue: "5",
    description: "공급업체 견적 요청서 발송 후 기본 회신 대기 기한",
  },
  {
    key: "ocr_confidence_threshold",
    label: "OCR 신뢰도 경고 임계치 (%)",
    inputType: "decimal",
    defaultValue: "70.00",
    description: "기준 미만 시 불확실 필드 하이라이트 및 담당자 검토 요청",
  },
  {
    key: "rag_similarity_threshold",
    label: "지식검색 유사도 임계치",
    inputType: "decimal",
    defaultValue: "0.65",
    description: "코사인 유사도 미달 시 환각 차단 응답 (사내 문서 검증 기준값)",
    badge: "검증 기준",
  },
  {
    key: "rag_top_k",
    label: "지식검색 최대 참조 청크 수",
    inputType: "integer",
    defaultValue: "5",
    description: "벡터 검색 상위 참조 문서 조각 개수",
  },
  {
    key: "agent_max_steps",
    label: "AI 에이전트 최대 도구 호출 단계",
    inputType: "integer",
    defaultValue: "12",
    description: "단일 실행당 최대 도구 호출 안전 한도",
  },
  {
    key: "new_customer_default_payment_terms",
    label: "신규 거래처 기본 결제 조건",
    inputType: "text",
    defaultValue: "30% Advance, 70% Prior to Shipment",
    description: "신규 고객사 초안 생성 시 서버에서 자동 적용되는 기본 결제 조건",
  },
  {
    key: "supplier_comparison_policy",
    label: "공급업체 비교 정렬 정책",
    inputType: "text",
    defaultValue: "TOTAL_COST_ASC_THEN_LEAD_TIME_ASC",
    description: "총액 최저 → 납기 최단 우선 추천 기준",
  },
  {
    key: "gemini_model",
    label: "기본 AI 추론 모델",
    inputType: "text",
    defaultValue: "gemini-3.5-flash-lite",
    description: "문서 구조화 추출 및 AI 에이전트 추론 기본 모델",
  },
];

const DEFAULT_SETTINGS_FORM: Record<SettingKey, string> = Object.fromEntries(
  CANONICAL_SETTINGS.map((item) => [item.key, item.defaultValue]),
) as Record<SettingKey, string>;

const SYNC_TYPE_LABELS: Record<ErpSyncType, string> = {
  PRODUCTS_SYNC: "품목 마스터 동기화",
  SUPPLIERS_SYNC: "공급업체 동기화",
  INVENTORY_CHECK: "실시간 재고 조회",
  PO_REGISTER: "발주서 ERP 등록",
  PRICE_HISTORY_UPDATE: "구매단가 이력 갱신",
};

function formatSyncTypeLabel(syncType: string): string {
  return SYNC_TYPE_LABELS[syncType as ErpSyncType] ?? "ERP 연동 작업";
}

function formatDirectionLabel(direction: "PULL" | "PUSH" | string): string {
  if (direction === "PULL") return "수신";
  if (direction === "PUSH") return "전송";
  return direction;
}

function formatEntityLabel(
  entityType: string | null | undefined,
  entityId: number | null | undefined,
): string {
  if (!entityType) return "-";
  const map: Record<string, string> = {
    PURCHASE_ORDER: "발주서",
    PRODUCT: "품목",
    SUPPLIER: "공급업체",
    CASE: "거래 건",
    RFQ_CASE: "거래 건",
  };
  const label = map[entityType.toUpperCase()] ?? entityType;
  return entityId ? `${label} #${entityId}` : label;
}

const PO_FAULT_TARGET_ENDPOINT = "POST /erp/v1/purchase-orders";

function getActivePoFaultRule(
  status: ErpFaultSimulationStatus | null,
): ErpFaultRuleItem | null {
  if (!status || !Array.isArray(status.rules)) return null;
  const normalizedTarget = PO_FAULT_TARGET_ENDPOINT.toUpperCase();
  const exactMatch = status.rules.find(
    (rule) =>
      rule.target_endpoint.trim().toUpperCase() === normalizedTarget &&
      rule.remaining_failures > 0,
  );
  if (exactMatch) return exactMatch;
  return status.rules.find((rule) => rule.remaining_failures > 0) ?? null;
}

function formatError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    return err.message || fallback;
  }
  return fallback;
}

function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("ko-KR", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function isErpConnected(health: ErpHealthDetail | null): boolean {
  if (!health) return false;
  const s = String(health.status || "").toLowerCase();
  return ["ok", "connected", "healthy", "up"].includes(s);
}

function resolveSyncMessage(res: ErpSyncMasterResponse): string {
  const products =
    res.products_synced ?? res.synced_products ?? res.synced_count ?? null;
  const suppliers =
    res.suppliers_checked ??
    res.suppliers_synced ??
    res.synced_suppliers ??
    null;
  const parts: string[] = [];
  if (products !== null) {
    if (
      res.products_created !== undefined &&
      res.products_updated !== undefined
    ) {
      parts.push(
        `품목 ${products}건 (신규 ${res.products_created} / 갱신 ${res.products_updated})`,
      );
    } else {
      parts.push(`품목 ${products}건`);
    }
  }
  if (suppliers !== null) parts.push(`공급업체 조회 ${suppliers}건`);
  if (res.duration_ms !== undefined && res.duration_ms !== null) {
    parts.push(`${res.duration_ms}ms`);
  }
  if (parts.length > 0) {
    return `ERP 마스터 동기화 완료 (${parts.join(" · ")})`;
  }
  return res.message || "ERP 마스터 동기화가 완료되었습니다.";
}

function SyncStatusBadge({ status }: { status: ErpSyncStatus }) {
  if (status === "SUCCESS") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
        성공
      </span>
    );
  }
  if (status === "RETRYING") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800">
        <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
        재시도 중
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 text-[11px] font-semibold text-rose-700">
      <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />
      실패
    </span>
  );
}

export default function SystemPage() {
  const { user: currentUser, isManager } = useAuth();
  const [activeTab, setActiveTab] = useState<SystemTab>("erp");

  // -------------------------------------------------------------------------
  // Tab 1: Live ERP Sync, Fault Simulation & Logs state
  // -------------------------------------------------------------------------
  const [erpHealth, setErpHealth] = useState<ErpHealthDetail | null>(null);
  const [erpHealthLoading, setErpHealthLoading] = useState(false);
  const [erpHealthLatencyFallback, setErpHealthLatencyFallback] = useState<
    number | null
  >(null);

  const [faultSim, setFaultSim] = useState<ErpFaultSimulationStatus | null>(
    null,
  );
  const [faultSimLoading, setFaultSimLoading] = useState(false);
  const [faultSimBusy, setFaultSimBusy] = useState(false);
  const [faultSimMessage, setFaultSimMessage] = useState<string | null>(null);
  const [faultSimError, setFaultSimError] = useState<string | null>(null);

  const [syncLogs, setSyncLogs] = useState<ErpSyncLogItem[]>([]);
  const [syncLogsTotal, setSyncLogsTotal] = useState(0);
  const [syncLogsLoading, setSyncLogsLoading] = useState(false);
  const [syncTypeFilter, setSyncTypeFilter] = useState<SyncTypeFilter>("ALL");
  const [syncStatusFilter, setSyncStatusFilter] =
    useState<SyncStatusFilter>("ALL");
  const [syncingMaster, setSyncingMaster] = useState(false);
  const [syncActionError, setSyncActionError] = useState<string | null>(null);
  const [syncLogsError, setSyncLogsError] = useState<string | null>(null);
  const [erpSuccess, setErpSuccess] = useState<string | null>(null);
  const [retryingLogId, setRetryingLogId] = useState<number | null>(null);
  const [logRetryFeedback, setLogRetryFeedback] = useState<string | null>(null);

  // -------------------------------------------------------------------------
  // Tab 2: Live Settings & Policies state
  // -------------------------------------------------------------------------
  const [settingsForm, setSettingsForm] = useState<Record<SettingKey, string>>(
    DEFAULT_SETTINGS_FORM,
  );
  const [settingsLoading, setSettingsLoading] = useState(false);
  const [settingsSaving, setSettingsSaving] = useState(false);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [settingsSuccess, setSettingsSuccess] = useState<string | null>(null);
  const [settingsDirty, setSettingsDirty] = useState(false);

  // -------------------------------------------------------------------------
  // Tab 3: Live Users & Roles state (MANAGER only)
  // -------------------------------------------------------------------------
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

  // -------------------------------------------------------------------------
  // Tab 1 Loaders & Actions
  // -------------------------------------------------------------------------
  const loadErpHealth = useCallback(async () => {
    setErpHealthLoading(true);
    const started = performance.now();
    try {
      const data = await apiFetch<ErpHealthDetail>("/api/v1/erp/health");
      setErpHealth(data);
      setErpHealthLatencyFallback(Math.round(performance.now() - started));
    } catch (err) {
      setErpHealth({
        status: "disconnected",
        error: formatError(err, "모의 ERP 연결 상태를 확인할 수 없습니다."),
      });
      setErpHealthLatencyFallback(null);
    } finally {
      setErpHealthLoading(false);
    }
  }, []);

  const loadFaultSimulation = useCallback(async () => {
    setFaultSimLoading(true);
    try {
      const data = await apiFetch<ErpFaultSimulationStatus>(
        "/api/v1/erp/simulate-failure",
      );
      setFaultSim(data);
    } catch {
      // Hide panel cleanly if endpoint reports disabled or unavailable
      setFaultSim(null);
    } finally {
      setFaultSimLoading(false);
    }
  }, []);

  const loadSyncLogs = useCallback(async () => {
    setSyncLogsLoading(true);
    setSyncLogsError(null);
    try {
      const params = new URLSearchParams();
      if (syncTypeFilter !== "ALL") params.set("sync_type", syncTypeFilter);
      if (syncStatusFilter !== "ALL") params.set("status", syncStatusFilter);
      const query = params.toString();
      const data = await apiFetch<ErpSyncLogListResponse>(
        `/api/v1/erp/sync-logs${query ? `?${query}` : ""}`,
      );
      setSyncLogs(data.items ?? []);
      setSyncLogsTotal(data.total ?? data.items?.length ?? 0);
    } catch (err) {
      setSyncLogsError(
        formatError(err, "ERP 동기화 로그를 불러오지 못했습니다."),
      );
    } finally {
      setSyncLogsLoading(false);
    }
  }, [syncTypeFilter, syncStatusFilter]);

  async function handleRunMasterSync() {
    setSyncingMaster(true);
    setSyncActionError(null);
    setErpSuccess(null);
    try {
      const res = await apiFetch<ErpSyncMasterResponse>(
        "/api/v1/erp/sync/master",
        { method: "POST" },
      );
      setErpSuccess(resolveSyncMessage(res));
      await Promise.all([loadErpHealth(), loadSyncLogs()]);
    } catch (err) {
      setSyncActionError(
        formatError(err, "모의 ERP 마스터 동기화 실행 중 오류가 발생했습니다."),
      );
      await loadSyncLogs();
    } finally {
      setSyncingMaster(false);
    }
  }

  async function handleConfigureFault(failNextN: number) {
    setFaultSimBusy(true);
    setFaultSimError(null);
    setFaultSimMessage(null);
    try {
      const payload: ErpFaultSimulationRequest = {
        target_endpoint: PO_FAULT_TARGET_ENDPOINT,
        fail_next_n: failNextN,
        status_code: 503,
      };
      const updated = await apiFetch<ErpFaultSimulationStatus>(
        "/api/v1/erp/simulate-failure",
        {
          method: "POST",
          body: payload,
        },
      );
      setFaultSim(updated);
      const activeRule = getActivePoFaultRule(updated);
      if (activeRule && activeRule.remaining_failures > 0) {
        setFaultSimMessage(
          `다음 발주 등록 ${activeRule.remaining_failures}회 ${activeRule.status_code} 장애가 예약되었습니다. 거래 건 상세에서 발주서를 생성한 뒤 같은 중복 방지 키 재시도를 테스트할 수 있습니다.`,
        );
      } else {
        setFaultSimMessage(
          "장애 주입 설정이 해제되었습니다. 모든 ERP 요청이 정상 동작합니다.",
        );
      }
    } catch (err) {
      setFaultSimError(
        formatError(err, "장애 시뮬레이션 설정 변경에 실패했습니다."),
      );
    } finally {
      setFaultSimBusy(false);
    }
  }

  async function handleRetrySyncLog(logId: number) {
    setRetryingLogId(logId);
    setSyncLogsError(null);
    setLogRetryFeedback(null);
    try {
      const res = await apiFetch<ErpSyncLogRetryResponse>(
        `/api/v1/erp/sync-logs/${logId}/retry`,
        { method: "POST" },
      );
      if (res.status === "FAILED") {
        setSyncLogsError(
          `로그 #${logId} 재시도 실패 — ${res.message || "ERP 연동 처리에 실패했습니다."}`,
        );
      } else if (res.status === "SUCCESS") {
        const replayNote = res.idempotent_replay
          ? " (중복 방지 복구 완료)"
          : "";
        const erpPoNote = res.erp_po_no
          ? ` · ERP 발주번호 ${res.erp_po_no}`
          : "";
        setLogRetryFeedback(
          `로그 #${logId} 재시도 완료${replayNote}${erpPoNote}${
            res.message ? ` — ${res.message}` : ""
          }`,
        );
      } else {
        setSyncLogsError(
          `로그 #${logId} 재시도 상태 확인 필요 — ${res.message || "결과를 확인해 주세요."}`,
        );
      }
      await Promise.all([loadSyncLogs(), loadFaultSimulation()]);
    } catch (err) {
      setSyncLogsError(
        formatError(err, `로그 #${logId} 재시도 실행에 실패했습니다.`),
      );
      await Promise.all([loadSyncLogs(), loadFaultSimulation()]);
    } finally {
      setRetryingLogId(null);
    }
  }

  // -------------------------------------------------------------------------
  // Tab 2 Loaders & Actions
  // -------------------------------------------------------------------------
  const loadSettings = useCallback(async () => {
    setSettingsLoading(true);
    setSettingsError(null);
    try {
      const data = await apiFetch<SystemSettings>("/api/v1/settings");
      const nextForm: Record<SettingKey, string> = {
        ...DEFAULT_SETTINGS_FORM,
      };
      for (const meta of CANONICAL_SETTINGS) {
        const raw = data[meta.key];
        if (raw !== undefined && raw !== null) {
          nextForm[meta.key] = String(raw);
        }
      }
      setSettingsForm(nextForm);
      setSettingsDirty(false);
    } catch (err) {
      setSettingsError(formatError(err, "운영 설정값을 불러오지 못했습니다."));
    } finally {
      setSettingsLoading(false);
    }
  }, []);

  async function handleSaveSettings(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!isManager) return;
    setSettingsSaving(true);
    setSettingsError(null);
    setSettingsSuccess(null);

    try {
      const payload: Partial<SystemSettings> = {};
      for (const meta of CANONICAL_SETTINGS) {
        const rawStr = settingsForm[meta.key].trim();
        if (meta.inputType === "integer") {
          const parsed = Number.parseInt(rawStr, 10);
          if (Number.isNaN(parsed)) {
            setSettingsError(`'${meta.label}' 항목은 정수여야 합니다.`);
            setSettingsSaving(false);
            return;
          }
          (payload as Record<string, unknown>)[meta.key] = parsed;
        } else if (meta.inputType === "decimal") {
          if (rawStr === "" || Number.isNaN(Number(rawStr))) {
            setSettingsError(`'${meta.label}' 항목은 숫자여야 합니다.`);
            setSettingsSaving(false);
            return;
          }
          (payload as Record<string, unknown>)[meta.key] = rawStr;
        } else {
          (payload as Record<string, unknown>)[meta.key] = rawStr;
        }
      }

      const updated = await apiFetch<SystemSettings>("/api/v1/settings", {
        method: "PATCH",
        body: payload,
      });
      const syncedForm: Record<SettingKey, string> = {
        ...DEFAULT_SETTINGS_FORM,
      };
      for (const meta of CANONICAL_SETTINGS) {
        const raw = updated[meta.key];
        if (raw !== undefined && raw !== null) {
          syncedForm[meta.key] = String(raw);
        }
      }
      setSettingsForm(syncedForm);
      setSettingsDirty(false);
      setSettingsSuccess(
        "중앙 무역·가격·AI 정책 설정(12개 항목)이 저장되었습니다.",
      );
    } catch (err) {
      setSettingsError(
        formatError(err, "설정값 저장 중 오류가 발생했습니다."),
      );
    } finally {
      setSettingsSaving(false);
    }
  }

  // -------------------------------------------------------------------------
  // Tab 3 Loaders & Actions (Users & Roles)
  // -------------------------------------------------------------------------
  const loadUsers = useCallback(async () => {
    if (!isManager) return;
    setUsersLoading(true);
    setUsersError(null);
    try {
      const data = await apiFetch<UserListResponse>("/api/v1/users");
      setUsers(data.items ?? []);
    } catch (err) {
      setUsersError(formatError(err, "사용자 목록을 불러오지 못했습니다."));
    } finally {
      setUsersLoading(false);
    }
  }, [isManager]);

  useEffect(() => {
    if (activeTab === "erp") {
      void loadErpHealth();
      void loadFaultSimulation();
    }
  }, [activeTab, loadErpHealth, loadFaultSimulation]);

  useEffect(() => {
    if (activeTab === "erp") {
      void loadSyncLogs();
    }
  }, [activeTab, loadSyncLogs]);

  useEffect(() => {
    if (activeTab === "settings") {
      void loadSettings();
    }
  }, [activeTab, loadSettings]);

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
        `신규 사용자 '${created.full_name}' 계정이 생성되었습니다.`,
      );
    } catch (err) {
      setUsersError(formatError(err, "사용자 생성 중 오류가 발생했습니다."));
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
        `'${updated.full_name}' 계정이 업데이트되었습니다 (${
          updated.role === "MANAGER" ? "부서장" : "실무자"
        } · ${updated.is_active ? "활성" : "비활성"}).`,
      );
    } catch (err) {
      setUsersError(
        formatError(err, "사용자 정보 수정 중 오류가 발생했습니다."),
      );
    } finally {
      setUpdatingUserId(null);
    }
  }

  const connected = isErpConnected(erpHealth);
  const displayLatency = erpHealth?.latency_ms ?? erpHealthLatencyFallback;
  const activeFaultRule = getActivePoFaultRule(faultSim);
  const isFaultArmed = (activeFaultRule?.remaining_failures ?? 0) > 0;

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
          ERP 연동 및 로그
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
          운영 정책 설정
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
          사용자 및 권한
          {!isManager && <Lock className="h-3 w-3 opacity-70" />}
        </button>
      </div>

      {/* =================================================================== */}
      {/* TAB 1: ERP SYNC, FAULT SIMULATION & LOGS (LIVE)                     */}
      {/* =================================================================== */}
      {activeTab === "erp" && (
        <div className="space-y-5">
          {/* Health & Master Sync Card */}
          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-200 bg-sky-50 px-2.5 py-0.5 text-[11px] font-semibold text-sky-800">
                    시연용 모의 ERP 서버
                  </span>
                  {erpHealthLoading && !erpHealth ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      상태 확인 중...
                    </span>
                  ) : connected ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
                      <span className="h-2 w-2 rounded-full bg-emerald-500" />
                      정상 연결됨
                      {displayLatency !== null && (
                        <span className="inline-flex items-center gap-0.5 font-mono text-[10px] opacity-80">
                          <Activity className="h-3 w-3" />
                          {displayLatency}ms
                        </span>
                      )}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full border border-rose-200 bg-rose-50 px-2.5 py-0.5 text-[11px] font-semibold text-rose-700">
                      <AlertTriangle className="h-3 w-3" />
                      연결 끊김
                    </span>
                  )}
                </div>
                <h2 className="mt-2.5 text-base font-bold text-slate-900">
                  모의 ERP 연동 상태 및 마스터 동기화
                </h2>
                <p className="mt-1 text-xs text-slate-500">
                  실제 상용 ERP가 아닌 포트폴리오 시연용 모의 ERP 서비스와
                  API 인증 및 중복 방지 키를 사용해 통신합니다.
                </p>
                {(erpHealth?.error ||
                  (typeof erpHealth?.details?.error === "string" &&
                    erpHealth.details.error)) && (
                  <p className="mt-1.5 text-xs text-rose-600">
                    연결 오류:{" "}
                    {erpHealth.error || String(erpHealth.details?.error)}
                  </p>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void loadErpHealth()}
                  disabled={erpHealthLoading}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${erpHealthLoading ? "animate-spin" : ""}`}
                  />
                  상태 재확인
                </button>
                <button
                  type="button"
                  onClick={() => void handleRunMasterSync()}
                  disabled={syncingMaster}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${syncingMaster ? "animate-spin" : ""}`}
                  />
                  {syncingMaster ? "동기화 실행 중..." : "ERP 마스터 동기화 실행"}
                </button>
              </div>
            </div>

            {syncActionError && (
              <div className="mt-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{syncActionError}</span>
              </div>
            )}

            {erpSuccess && (
              <div className="mt-4 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-700">
                <CheckCircle2 className="h-4 w-4 shrink-0" />
                <span>{erpSuccess}</span>
              </div>
            )}
          </div>

          {/* Live Fault Simulation Panel (rendered only when enabled) */}
          {faultSim?.simulation_enabled && (
            <div className="rounded-xl border border-amber-200 bg-white p-5 shadow-sm">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800">
                      <Zap className="h-3 w-3" />
                      장애·재시도 시뮬레이션 테스트 패널
                    </span>
                    {faultSimLoading ? (
                      <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        상태 조회 중...
                      </span>
                    ) : isFaultArmed && activeFaultRule ? (
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-900">
                        <ShieldAlert className="h-3.5 w-3.5 text-amber-700" />
                        다음 발주 등록 {activeFaultRule.remaining_failures}회{" "}
                        {activeFaultRule.status_code} 장애 예약됨
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
                        <ShieldCheck className="h-3.5 w-3.5" />
                        정상 동작
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-slate-600">
                    ERP 발주 등록 시 일시적 503 장애를 의도적으로 발생시킨 뒤,
                    같은 중복 방지 키로 재시도 시 중복 발주 없이 안전하게 복구되는
                    흐름을 검증할 수 있습니다.
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={faultSimBusy}
                    onClick={() => void handleConfigureFault(1)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3.5 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-amber-700 disabled:opacity-50"
                  >
                    {faultSimBusy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Zap className="h-3.5 w-3.5" />
                    )}
                    다음 ERP 발주 등록 1회 503 장애 주입
                  </button>
                  <button
                    type="button"
                    disabled={faultSimBusy || !isFaultArmed}
                    onClick={() => void handleConfigureFault(0)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    장애 해제
                  </button>
                </div>
              </div>

              {faultSimMessage && (
                <div className="mt-3 flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50/80 px-3.5 py-2.5 text-xs text-amber-900">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-amber-700" />
                  <span>{faultSimMessage}</span>
                </div>
              )}

              {faultSimError && (
                <div className="mt-3 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{faultSimError}</span>
                </div>
              )}
            </div>
          )}

          {/* Sync Logs Table */}
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  ERP 동기화 및 발주 등록 감사 로그
                </h3>
                <p className="text-xs text-slate-500">
                  총 <strong className="text-slate-900">{syncLogsTotal}</strong>
                  건의 동기화·조회·발주 등록 이력 (실패 건 즉시 재시도 가능)
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  aria-label="동기화 유형 필터"
                  value={syncTypeFilter}
                  onChange={(e) =>
                    setSyncTypeFilter(e.target.value as SyncTypeFilter)
                  }
                  className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="ALL">전체 유형</option>
                  <option value="PRODUCTS_SYNC">품목 마스터 동기화</option>
                  <option value="SUPPLIERS_SYNC">공급업체 동기화</option>
                  <option value="INVENTORY_CHECK">실시간 재고 조회</option>
                  <option value="PO_REGISTER">발주서 ERP 등록</option>
                  <option value="PRICE_HISTORY_UPDATE">
                    구매단가 이력 갱신
                  </option>
                </select>
                <select
                  aria-label="동기화 상태 필터"
                  value={syncStatusFilter}
                  onChange={(e) =>
                    setSyncStatusFilter(e.target.value as SyncStatusFilter)
                  }
                  className="rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="ALL">전체 상태</option>
                  <option value="SUCCESS">성공</option>
                  <option value="FAILED">실패</option>
                  <option value="RETRYING">재시도 중</option>
                </select>
                <button
                  type="button"
                  onClick={() => void loadSyncLogs()}
                  disabled={syncLogsLoading}
                  className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${syncLogsLoading ? "animate-spin" : ""}`}
                  />
                  새로고침
                </button>
              </div>
            </div>

            <div className="space-y-4 p-6">
              {logRetryFeedback && (
                <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-800">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
                  <span>{logRetryFeedback}</span>
                </div>
              )}

              {syncLogsError && (
                <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                  <AlertCircle className="h-4 w-4 shrink-0" />
                  <span>{syncLogsError}</span>
                </div>
              )}

              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="whitespace-nowrap min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 font-semibold text-slate-600">
                    <tr>
                      <th className="px-4 py-3">일시</th>
                      <th className="px-4 py-3">유형 / 방향</th>
                      <th className="px-4 py-3">상태</th>
                      <th className="px-4 py-3">응답 코드</th>
                      <th className="px-4 py-3">지연 (ms)</th>
                      <th className="px-4 py-3">중복 방지 키</th>
                      <th className="px-4 py-3">오류 / 대상</th>
                      <th className="px-4 py-3 text-right">작업</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white">
                    {syncLogsLoading && syncLogs.length === 0 ? (
                      <tr>
                        <td
                          colSpan={8}
                          className="px-4 py-10 text-center text-slate-500"
                        >
                          <Loader2 className="mx-auto h-5 w-5 animate-spin text-sky-600" />
                          <p className="mt-2">동기화 로그를 불러오는 중...</p>
                        </td>
                      </tr>
                    ) : syncLogs.length === 0 ? (
                      <tr>
                        <td
                          colSpan={8}
                          className="px-4 py-10 text-center text-slate-500"
                        >
                          기록된 ERP 동기화 로그가 없습니다. 상단의{" "}
                          <strong>ERP 마스터 동기화 실행</strong> 버튼을 눌러
                          동기화를 시작하세요.
                        </td>
                      </tr>
                    ) : (
                      syncLogs.map((log) => {
                        const isRetrying = retryingLogId === log.id;
                        return (
                          <tr key={log.id} className="hover:bg-slate-50/70">
                            <td className="whitespace-nowrap px-4 py-3 font-mono text-[11px] text-slate-600">
                              {formatTimestamp(log.created_at)}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3">
                              <span className="font-semibold text-slate-900">
                                {formatSyncTypeLabel(log.sync_type)}
                              </span>
                              <span className="ml-1.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">
                                {formatDirectionLabel(log.direction)}
                              </span>
                            </td>
                            <td className="whitespace-nowrap px-4 py-3">
                              <SyncStatusBadge status={log.status} />
                            </td>
                            <td className="whitespace-nowrap px-4 py-3 font-mono text-slate-700">
                              {log.http_status ?? "-"}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3 font-mono text-slate-700">
                              {log.duration_ms !== null &&
                              log.duration_ms !== undefined
                                ? `${log.duration_ms}ms`
                                : "-"}
                            </td>
                            <td
                              className="max-w-[140px] truncate px-4 py-3 font-mono text-[11px] text-slate-500"
                              title={log.idempotency_key ?? undefined}
                            >
                              {log.idempotency_key
                                ? log.idempotency_key.slice(0, 12)
                                : "-"}
                            </td>
                            <td className="max-w-xs truncate px-4 py-3 text-slate-600">
                              {log.error_message ? (
                                <span
                                  className="text-rose-600"
                                  title={log.error_message}
                                >
                                  {log.error_message}
                                </span>
                              ) : (
                                formatEntityLabel(
                                  log.entity_type,
                                  log.entity_id,
                                )
                              )}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3 text-right">
                              {log.status === "FAILED" ? (
                                <button
                                  type="button"
                                  disabled={isRetrying}
                                  onClick={() => void handleRetrySyncLog(log.id)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1 text-[11px] font-semibold text-amber-900 transition hover:bg-amber-100 disabled:opacity-50"
                                >
                                  {isRetrying ? (
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                  ) : (
                                    <RotateCcw className="h-3 w-3" />
                                  )}
                                  재시도
                                </button>
                              ) : (
                                <span className="text-slate-300">-</span>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* =================================================================== */}
      {/* TAB 2: SETTINGS & POLICIES (LIVE — 12 Canonical Keys)               */}
      {/* =================================================================== */}
      {activeTab === "settings" && (
        <form
          onSubmit={handleSaveSettings}
          className="rounded-xl border border-slate-200 bg-white shadow-sm"
        >
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                중앙 무역·가격·AI 운영 정책 설정 (12개 표준 항목)
              </h2>
              <p className="text-xs text-slate-500">
                AI 에이전트는 본 정책값을 읽기 전용으로만 참조하며, 변경 및
                저장은 부서장 계정 전용입니다.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void loadSettings()}
                disabled={settingsLoading}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${settingsLoading ? "animate-spin" : ""}`}
                />
                새로고침
              </button>
              <button
                type="submit"
                disabled={!isManager || settingsSaving || settingsLoading}
                title={
                  isManager
                    ? "변경된 정책 설정을 저장합니다"
                    : "부서장 권한이 필요합니다"
                }
                className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-semibold transition ${
                  isManager
                    ? "bg-[#0f172a] text-white hover:bg-slate-800 disabled:opacity-60"
                    : "cursor-not-allowed border border-slate-200 bg-slate-100 text-slate-400"
                }`}
              >
                {settingsSaving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : !isManager ? (
                  <Lock className="h-3.5 w-3.5" />
                ) : (
                  <Save className="h-3.5 w-3.5" />
                )}
                {isManager
                  ? settingsDirty
                    ? "변경사항 저장"
                    : "설정 저장"
                  : "설정 저장 (읽기 전용)"}
              </button>
            </div>
          </div>

          <div className="space-y-4 p-6">
            {!isManager && (
              <div className="flex items-center gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-800">
                <Lock className="h-4 w-4 shrink-0 text-amber-600" />
                실무자 계정은 정책 설정을 조회만 할 수 있습니다. 수정하려면
                부서장 권한이 필요합니다.
              </div>
            )}

            {settingsError && (
              <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{settingsError}</span>
              </div>
            )}

            {settingsSuccess && (
              <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-700">
                <CheckCircle2 className="h-4 w-4 shrink-0" />
                <span>{settingsSuccess}</span>
              </div>
            )}

            {settingsLoading ? (
              <div className="flex items-center justify-center py-12 text-xs text-slate-500">
                <Loader2 className="mr-2 h-5 w-5 animate-spin text-sky-600" />
                정책 설정값을 불러오는 중...
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {CANONICAL_SETTINGS.map((setting) => (
                  <div
                    key={setting.key}
                    className="rounded-lg border border-slate-200 bg-slate-50/60 p-4"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <label
                        htmlFor={`setting-${setting.key}`}
                        className="flex items-center gap-1.5 text-xs font-bold text-slate-800"
                      >
                        <span>{setting.label}</span>
                        {setting.badge && (
                          <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
                            {setting.badge}
                          </span>
                        )}
                      </label>
                    </div>
                    <input
                      id={`setting-${setting.key}`}
                      type={setting.inputType === "integer" ? "number" : "text"}
                      step={setting.inputType === "integer" ? "1" : undefined}
                      value={settingsForm[setting.key]}
                      onChange={(e) => {
                        setSettingsForm((prev) => ({
                          ...prev,
                          [setting.key]: e.target.value,
                        }));
                        setSettingsDirty(true);
                        setSettingsSuccess(null);
                      }}
                      readOnly={!isManager}
                      disabled={!isManager}
                      className="mt-2 w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-900 focus:border-sky-500 focus:outline-none disabled:cursor-not-allowed disabled:bg-slate-100 disabled:text-slate-600"
                    />
                    <p className="mt-1.5 text-[11px] text-slate-500">
                      {setting.description}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </form>
      )}

      {/* =================================================================== */}
      {/* TAB 3: USERS & ROLES (LIVE API WIRED for MANAGER)                   */}
      {/* =================================================================== */}
      {activeTab === "users" && (
        <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-6 py-4">
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                사용자 계정 및 역할 관리
              </h2>
              <p className="text-xs text-slate-500">
                사내 실무자 및 부서장 계정 생성·권한 전환·활성 상태 관리 (부서장
                전용)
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
                부서장 권한이 필요합니다
              </h3>
              <p className="mt-1 max-w-md text-xs text-slate-500">
                사용자 목록 조회, 계정 생성 및 권한 변경은 부서장 계정에서만
                접근할 수 있습니다.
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
                        placeholder="홍길동"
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
                        역할
                      </label>
                      <select
                        value={newRole}
                        onChange={(e) => setNewRole(e.target.value as UserRole)}
                        className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                      >
                        <option value="STAFF">실무자</option>
                        <option value="MANAGER">부서장</option>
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
                      {creating && (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      )}
                      계정 생성
                    </button>
                  </div>
                </form>
              )}

              {/* Users Table */}
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="whitespace-nowrap min-w-full divide-y divide-slate-200 text-left text-xs">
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
                        const nextRoleLabel =
                          nextRole === "MANAGER" ? "부서장" : "실무자";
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
                                      : `${nextRoleLabel} 역할로 전환`
                                  }
                                  onClick={() =>
                                    void handleUpdateUser(item.id, {
                                      role: nextRole,
                                    })
                                  }
                                  className="rounded border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40"
                                >
                                  {nextRoleLabel}로 변경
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
