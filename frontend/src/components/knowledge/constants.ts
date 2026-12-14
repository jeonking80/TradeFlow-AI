import { ApiError } from "@/lib/api";
import type { KnowledgeCategory, KnowledgeIndexStatus } from "@/lib/types";

export interface KnowledgeCategoryMeta {
  value: KnowledgeCategory;
  label: string;
  badgeClass: string;
}

export const KNOWLEDGE_CATEGORIES: KnowledgeCategoryMeta[] = [
  {
    value: "SALES_POLICY",
    label: "해외영업 규정",
    badgeClass: "border-sky-200 bg-sky-50 text-sky-700",
  },
  {
    value: "QUOTATION_GUIDE",
    label: "견적 지침",
    badgeClass: "border-indigo-200 bg-indigo-50 text-indigo-700",
  },
  {
    value: "PRODUCT_CATALOG",
    label: "품목 카탈로그",
    badgeClass: "border-teal-200 bg-teal-50 text-teal-700",
  },
  {
    value: "CUSTOMER_GUIDE",
    label: "거래처 지침",
    badgeClass: "border-violet-200 bg-violet-50 text-violet-700",
  },
  {
    value: "TRADE_MANUAL",
    label: "무역 매뉴얼",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
  },
  {
    value: "OTHER",
    label: "기타",
    badgeClass: "border-slate-200 bg-slate-100 text-slate-700",
  },
];

const CATEGORY_MAP: Record<KnowledgeCategory, KnowledgeCategoryMeta> =
  KNOWLEDGE_CATEGORIES.reduce(
    (acc, item) => {
      acc[item.value] = item;
      return acc;
    },
    {} as Record<KnowledgeCategory, KnowledgeCategoryMeta>,
  );

export function getKnowledgeCategoryLabel(category: KnowledgeCategory): string {
  return CATEGORY_MAP[category]?.label ?? "기타";
}

export function getKnowledgeCategoryBadgeClass(
  category: KnowledgeCategory,
): string {
  return (
    CATEGORY_MAP[category]?.badgeClass ??
    "border-slate-200 bg-slate-100 text-slate-700"
  );
}

export interface IndexStatusMeta {
  label: string;
  badgeClass: string;
  dotClass: string;
}

export const INDEX_STATUS_META: Record<KnowledgeIndexStatus, IndexStatusMeta> = {
  INDEXED: {
    label: "인덱싱 완료",
    badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-700",
    dotClass: "bg-emerald-500",
  },
  PENDING: {
    label: "처리 중",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    dotClass: "bg-amber-500 animate-pulse",
  },
  FAILED: {
    label: "실패",
    badgeClass: "border-rose-200 bg-rose-50 text-rose-700",
    dotClass: "bg-rose-500",
  },
};

export function formatSimilarityScore(score: number | null | undefined): string {
  if (score === null || score === undefined || Number.isNaN(score)) {
    return "-";
  }
  return score.toFixed(2);
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatKoreanDateTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "-";
  return d.toLocaleString("ko-KR", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export type KnowledgeErrorContext = "list" | "upload" | "delete" | "query";

export function formatKnowledgeError(
  err: unknown,
  context: KnowledgeErrorContext,
): string {
  if (err instanceof ApiError) {
    if (err.status === 403) {
      return "MANAGER 권한이 필요합니다. 부서장 계정으로 로그인해 주세요.";
    }
    if (err.status === 404) {
      return context === "delete"
        ? "삭제할 사내 문서를 찾을 수 없습니다. 이미 삭제되었을 수 있습니다."
        : "요청한 사내 문서 정보를 찾을 수 없습니다.";
    }
    if (err.status === 409) {
      return "이미 동일한 내용의 PDF 문서가 사내 저장소에 등록되어 있습니다. 중복 문서는 다시 등록할 수 없습니다.";
    }
    if (err.status === 413) {
      return "업로드 가능한 최대 파일 크기(20MB)를 초과했습니다.";
    }
    if (err.status === 422 || err.status === 400) {
      if (context === "upload") {
        return "유효한 PDF 파일이 아니거나 텍스트를 추출할 수 없습니다. 손상되지 않은 텍스트 PDF 파일인지 확인해 주세요.";
      }
      if (context === "query") {
        return "질문 내용을 올바르게 입력해 주세요.";
      }
    }
    if (err.status === 503) {
      return "AI 임베딩 및 질의응답 서비스가 아직 구성되지 않았거나 일시적으로 응답할 수 없습니다. 시스템 관리자에게 문의해 주세요.";
    }
    if (err.status >= 500) {
      return "서버 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.";
    }
  }

  switch (context) {
    case "list":
      return "사내 문서 목록을 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.";
    case "upload":
      return "문서 업로드 및 벡터 인덱싱 중 오류가 발생했습니다. 파일 형식을 확인한 뒤 다시 시도해 주세요.";
    case "delete":
      return "문서 삭제 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.";
    case "query":
      return "질의응답 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.";
  }
}
