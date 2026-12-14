export type UserRole = "STAFF" | "MANAGER";

export type CaseStatus =
  | "RECEIVED"
  | "NEEDS_CLARIFICATION"
  | "WAITING_SUPPLIER_QUOTES"
  | "QUOTATION_PENDING_APPROVAL"
  | "APPROVED"
  | "ORDERED"
  | "INVOICED"
  | "CANCELLED";

export interface User {
  id: number;
  user_id?: number;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  last_login_at?: string | null;
  created_at?: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in?: number;
  user: User;
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  details?: Record<string, unknown>;
  request_id?: string;
}

export interface ApiErrorResponse {
  error?: ApiErrorDetail;
  code?: string;
  message?: string;
  details?: Record<string, unknown>;
  request_id?: string;
  detail?: string | ApiErrorDetail | Array<{ msg?: string; loc?: unknown[] }>;
}

export interface HealthResponse {
  status: string;
  service?: string;
  database?: string;
  erp?: string | { status?: string; latency_ms?: number };
  erp_status?: string;
  mock_erp?: string | { status?: string; latency_ms?: number };
  dependencies?: Record<string, unknown>;
}

export interface CreateUserRequest {
  email: string;
  password: string;
  full_name: string;
  role: UserRole;
}

export interface UpdateUserRequest {
  full_name?: string;
  role?: UserRole;
  is_active?: boolean;
}

export interface UserListResponse {
  items: User[];
  total: number;
  page?: number;
  page_size?: number;
  total_pages?: number;
}

export const CASE_STATUS_ORDER: CaseStatus[] = [
  "RECEIVED",
  "NEEDS_CLARIFICATION",
  "WAITING_SUPPLIER_QUOTES",
  "QUOTATION_PENDING_APPROVAL",
  "APPROVED",
  "ORDERED",
  "INVOICED",
  "CANCELLED",
];

export const CASE_STATUS_META: Record<
  CaseStatus,
  { labelKo: string; labelEn: string; badgeClass: string; dotClass: string }
> = {
  RECEIVED: {
    labelKo: "접수",
    labelEn: "Received",
    badgeClass: "bg-slate-100 text-slate-700 border-slate-200",
    dotClass: "bg-slate-500",
  },
  NEEDS_CLARIFICATION: {
    labelKo: "확인 필요",
    labelEn: "Needs Clarification",
    badgeClass: "bg-amber-50 text-amber-800 border-amber-200",
    dotClass: "bg-amber-500",
  },
  WAITING_SUPPLIER_QUOTES: {
    labelKo: "공급업체 회신 대기",
    labelEn: "Waiting Supplier Quotes",
    badgeClass: "bg-sky-50 text-sky-800 border-sky-200",
    dotClass: "bg-sky-500",
  },
  QUOTATION_PENDING_APPROVAL: {
    labelKo: "견적 승인 대기",
    labelEn: "Pending Approval",
    badgeClass: "bg-violet-50 text-violet-800 border-violet-200",
    dotClass: "bg-violet-500",
  },
  APPROVED: {
    labelKo: "견적 승인",
    labelEn: "Approved",
    badgeClass: "bg-indigo-50 text-indigo-800 border-indigo-200",
    dotClass: "bg-indigo-500",
  },
  ORDERED: {
    labelKo: "수주 확정",
    labelEn: "Ordered",
    badgeClass: "bg-teal-50 text-teal-800 border-teal-200",
    dotClass: "bg-teal-500",
  },
  INVOICED: {
    labelKo: "완료",
    labelEn: "Invoiced",
    badgeClass: "bg-emerald-50 text-emerald-800 border-emerald-200",
    dotClass: "bg-emerald-500",
  },
  CANCELLED: {
    labelKo: "종료",
    labelEn: "Cancelled",
    badgeClass: "bg-zinc-100 text-zinc-600 border-zinc-200",
    dotClass: "bg-zinc-400",
  },
};
