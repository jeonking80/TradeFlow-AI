"use client";

import Link from "next/link";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
} from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CopyCheck,
  Download,
  ExternalLink,
  Eye,
  FileCheck2,
  FileSpreadsheet,
  FileText,
  FolderSearch,
  Image as ImageIcon,
  Inbox,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  X,
} from "lucide-react";

import { formatCaseStatusLabel } from "@/components/cases/helpers";
import { OcrReviewModal } from "@/components/documents/OcrReviewModal";
import { ApiError, apiDownloadBlob, apiFetch } from "@/lib/api";
import type {
  AutomationDropResponse,
  AutomationJobItem,
  AutomationJobListResponse,
  AutomationJobStatus,
  AutomationScanInboxResponse,
  CaseListItem,
  CaseListResponse,
  DocumentListItem,
  DocumentListResponse,
  DocumentReviewResponse,
  DocumentType,
  DocumentUploadResponse,
  ExtractionMethod,
  ReviewStatus,
  UploadDocumentType,
} from "@/lib/types";

type DocumentsTab = "archive" | "automation";
type DocTypeFilter = "ALL" | "CUSTOMER_RFQ" | "SUPPLIER_QUOTE";
type ReviewStatusFilter = "ALL" | ReviewStatus;
type JobStatusFilter = "ALL" | AutomationJobStatus;
type JobTypeFilter = "ALL" | "WATCH_CUSTOMER_RFQ" | "WATCH_SUPPLIER_QUOTE";

const MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024; // 20MB
const ALLOWED_EXTENSIONS = [
  ".pdf",
  ".png",
  ".jpg",
  ".jpeg",
  ".tiff",
  ".tif",
  ".xlsx",
  ".txt",
];
const ACCEPT_ATTR = ALLOWED_EXTENSIONS.join(",");

interface DuplicateBannerState {
  message: string;
  existingDocumentId: number | null;
  existingCaseId: number | null;
}

function getExtension(filename: string): string {
  const dot = filename.lastIndexOf(".");
  if (dot === -1) return "";
  return filename.slice(dot).toLowerCase();
}

function getFileBaseName(pathOrName: string | null | undefined): string {
  if (!pathOrName) return "-";
  const normalized = pathOrName.replace(/\\/g, "/");
  const parts = normalized.split("/");
  return parts[parts.length - 1] || pathOrName;
}

function validateUploadFile(file: File): string | null {
  const ext = getExtension(file.name);
  if (!ALLOWED_EXTENSIONS.includes(ext)) {
    return `지원하지 않는 파일 형식(${ext || "알 수 없음"})입니다. 허용 형식: ${ALLOWED_EXTENSIONS.join(", ")}`;
  }
  if (file.size <= 0) {
    return "빈 파일은 업로드할 수 없습니다.";
  }
  if (file.size > MAX_FILE_SIZE_BYTES) {
    return `파일 크기가 최대 허용 용량(20MB)을 초과했습니다. (현재 ${(
      file.size /
      (1024 * 1024)
    ).toFixed(2)} MB)`;
  }
  return null;
}

function formatFileSize(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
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
  });
}

function parseConfidence(
  value: string | number | null | undefined,
): number | null {
  if (value === null || value === undefined || value === "") return null;
  const num = Number(value);
  if (Number.isNaN(num)) return null;
  return Math.max(0, Math.min(100, num));
}

function formatError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    return err.message || fallback;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

function formatExtractionMethodLabel(
  method: ExtractionMethod | null | undefined,
): string {
  if (!method) return "-";
  const labels: Record<ExtractionMethod, string> = {
    PYMUPDF: "PDF 텍스트",
    TESSERACT_OCR: "OCR 인식",
    OPENPYXL: "엑셀 파싱",
    PLAIN_TEXT: "텍스트 추출",
  };
  return labels[method] ?? "문서 추출";
}

function formatJobTypeLabel(jobType: string): string {
  switch (jobType) {
    case "WATCH_CUSTOMER_RFQ":
    case "CUSTOMER_RFQ":
      return "고객 견적 요청 접수";
    case "WATCH_SUPPLIER_QUOTE":
    case "SUPPLIER_QUOTE":
      return "공급업체 회신 추출";
    case "ERP_SCHEDULED_SYNC":
      return "ERP 정기 동기화";
    case "PLAYWRIGHT_ERP_CHECK":
      return "ERP 자동 점검";
    default:
      return "자동화 작업";
  }
}

function getJobId(job: AutomationJobItem): number {
  return job.job_id ?? job.id ?? 0;
}

function getJobHash(job: AutomationJobItem): string | null {
  return job.file_hash_sha256 || job.file_sha256 || null;
}

function formatAgentRunStatusKo(status: unknown): string | null {
  if (typeof status !== "string" || !status) return null;
  switch (status.toUpperCase()) {
    case "COMPLETED":
      return "완료";
    case "PAUSED":
      return "확인 대기";
    case "FAILED":
      return "실패";
    case "RUNNING":
      return "실행 중";
    default:
      return null;
  }
}

function formatJobSummary(job: AutomationJobItem): string | null {
  const summary = job.result_summary_json;
  if (summary && typeof summary === "object") {
    if (job.status === "SKIPPED_DUPLICATE") {
      const parts: string[] = ["중복 파일 차단"];
      const dupJobId = summary.duplicate_of_job_id;
      const existingDocId = summary.existing_document_id;
      const existingCaseId = summary.existing_case_id;
      if (typeof dupJobId === "number") {
        parts.push(`기존 작업 #${dupJobId}`);
      }
      if (typeof existingDocId === "number") {
        parts.push(`문서 #${existingDocId}`);
      }
      if (typeof existingCaseId === "number") {
        parts.push(`거래 건 #${existingCaseId}`);
      }
      return parts.join(" · ");
    }

    const parts: string[] = [];
    if (typeof summary.document_id === "number") {
      parts.push(`문서 #${summary.document_id}`);
    }
    if (typeof summary.case_no === "string" && summary.case_no.trim() !== "") {
      parts.push(`거래 건 ${summary.case_no}`);
    } else if (typeof summary.case_id === "number") {
      parts.push(`거래 건 #${summary.case_id}`);
    }
    if (
      typeof summary.ocr_confidence === "string" ||
      typeof summary.ocr_confidence === "number"
    ) {
      parts.push(`OCR ${summary.ocr_confidence}%`);
    }
    if (typeof summary.agent_run_id === "number") {
      const runStatusKo = formatAgentRunStatusKo(summary.agent_run_status);
      parts.push(
        `AI 실행 #${summary.agent_run_id}${runStatusKo ? ` (${runStatusKo})` : ""}`,
      );
    } else if (
      typeof summary.agent_error === "string" &&
      summary.agent_error.trim() !== ""
    ) {
      parts.push("AI 자동 실행 오류");
    }
    if (parts.length > 0) {
      return parts.join(" · ");
    }
  }
  return job.result_summary || null;
}

function FileTypeIcon({ filename }: { filename: string }) {
  const ext = getExtension(filename);
  if (ext === ".xlsx") {
    return <FileSpreadsheet className="h-4 w-4 shrink-0 text-emerald-600" />;
  }
  if ([".png", ".jpg", ".jpeg", ".tiff", ".tif"].includes(ext)) {
    return <ImageIcon className="h-4 w-4 shrink-0 text-amber-600" />;
  }
  return <FileText className="h-4 w-4 shrink-0 text-sky-600" />;
}

function DocumentTypeBadge({ type }: { type: DocumentType }) {
  if (type === "CUSTOMER_RFQ") {
    return (
      <span className="inline-flex items-center rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 text-[11px] font-semibold text-sky-700">
        고객 견적 요청서
      </span>
    );
  }
  if (type === "SUPPLIER_QUOTE") {
    return (
      <span className="inline-flex items-center rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-700">
        공급업체 회신 견적
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-md border border-violet-200 bg-violet-50 px-2 py-0.5 text-[11px] font-semibold text-violet-700">
      사내 지식 문서
    </span>
  );
}

function ExtractionMethodBadge({
  method,
}: {
  method: ExtractionMethod | null | undefined;
}) {
  if (!method) {
    return <span className="text-[11px] text-slate-400">-</span>;
  }
  const colorMap: Record<ExtractionMethod, string> = {
    PYMUPDF: "border-emerald-200 bg-emerald-50 text-emerald-700",
    TESSERACT_OCR: "border-amber-200 bg-amber-50 text-amber-800",
    OPENPYXL: "border-teal-200 bg-teal-50 text-teal-700",
    PLAIN_TEXT: "border-slate-200 bg-slate-100 text-slate-700",
  };
  return (
    <span
      className={`inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-semibold ${colorMap[method]}`}
    >
      {formatExtractionMethodLabel(method)}
    </span>
  );
}

function ReviewStatusBadge({ status }: { status: ReviewStatus }) {
  if (status === "CONFIRMED") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
        확정 완료
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-[11px] font-semibold text-amber-800">
      <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
      검토 대기
    </span>
  );
}

function AutomationStatusBadge({ status }: { status: AutomationJobStatus }) {
  const styles: Record<
    AutomationJobStatus,
    { label: string; badgeClass: string; dotClass: string }
  > = {
    QUEUED: {
      label: "대기",
      badgeClass: "border-slate-200 bg-slate-100 text-slate-700",
      dotClass: "bg-slate-400",
    },
    RUNNING: {
      label: "실행 중",
      badgeClass: "border-sky-200 bg-sky-50 text-sky-700",
      dotClass: "bg-sky-500",
    },
    SUCCEEDED: {
      label: "완료",
      badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-700",
      dotClass: "bg-emerald-500",
    },
    SKIPPED_DUPLICATE: {
      label: "중복 건너뜀",
      badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
      dotClass: "bg-amber-500",
    },
    FAILED: {
      label: "실패",
      badgeClass: "border-rose-200 bg-rose-50 text-rose-700",
      dotClass: "bg-rose-500",
    },
  };
  const meta = styles[status] ?? styles.QUEUED;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${meta.badgeClass}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
      {meta.label}
    </span>
  );
}

interface DropResultCardProps {
  result: AutomationDropResponse;
  onDismiss: () => void;
  onOpenReview: (docId: number) => void;
}

function DropResultCard({
  result,
  onDismiss,
  onOpenReview,
}: DropResultCardProps) {
  const isDuplicate = result.status === "SKIPPED_DUPLICATE";
  const isFailed = result.status === "FAILED";
  const targetCaseId = result.case_id ?? result.existing_case_id;
  const targetDocId = result.document_id ?? result.existing_document_id;

  const containerClass = isDuplicate
    ? "border-amber-300 bg-amber-50/90 text-amber-900"
    : isFailed
      ? "border-rose-200 bg-rose-50 text-rose-900"
      : "border-emerald-200 bg-emerald-50/90 text-emerald-900";

  return (
    <div className={`mt-4 rounded-xl border p-4 text-xs ${containerClass}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-start gap-2.5 min-w-0">
          {isDuplicate ? (
            <CopyCheck className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
          ) : isFailed ? (
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
          ) : (
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
          )}
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-bold">
                {isDuplicate
                  ? "중복 파일 건너뜀"
                  : isFailed
                    ? "자동 처리 실패"
                    : "처리 완료"}
              </span>
              <span className="truncate font-medium opacity-90">
                {result.file_name}
              </span>
            </div>
            <p className="text-[11px] opacity-90">{result.message}</p>
            <div className="flex flex-wrap items-center gap-2 text-[10px] opacity-80">
              {result.file_hash_sha256 && (
                <span className="font-mono" title={result.file_hash_sha256}>
                  해시: {result.file_hash_sha256.slice(0, 12)}
                </span>
              )}
              {result.agent_run_id && (
                <span>· AI 자동 실행 #{result.agent_run_id} 완료</span>
              )}
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="결과 닫기"
          className="rounded p-0.5 opacity-60 hover:opacity-100"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {(targetCaseId || targetDocId) && (
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-black/5 pt-2.5">
          {targetCaseId && (
            <Link
              href={`/cases/${targetCaseId}`}
              className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-[11px] font-semibold text-white shadow-sm transition ${
                isDuplicate
                  ? "bg-amber-600 hover:bg-amber-700"
                  : "bg-emerald-700 hover:bg-emerald-800"
              }`}
            >
              {isDuplicate
                ? `기존 거래 건 #${targetCaseId} 열기`
                : result.case_no
                  ? `${result.case_no} 열기`
                  : `거래 건 #${targetCaseId} 열기`}
              <ExternalLink className="h-3 w-3" />
            </Link>
          )}
          {targetDocId && (
            <button
              type="button"
              onClick={() => onOpenReview(targetDocId)}
              className="inline-flex items-center gap-1 rounded-lg border border-black/15 bg-white/80 px-2.5 py-1.5 text-[11px] font-semibold text-slate-800 transition hover:bg-white"
            >
              <Eye className="h-3 w-3" />
              문서 OCR 검토
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export default function DocumentsInboxPage() {
  const [activeTab, setActiveTab] = useState<DocumentsTab>("archive");

  // -------------------------------------------------------------------------
  // Upload Form State (Tab 1: Archive)
  // -------------------------------------------------------------------------
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [uploadDocType, setUploadDocType] =
    useState<UploadDocumentType>("CUSTOMER_RFQ");
  const [uploadCaseId, setUploadCaseId] = useState("");
  const [uploadSupplierCode, setUploadSupplierCode] = useState("");
  const [autoCreateCase, setAutoCreateCase] = useState(true);

  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadResult, setUploadResult] =
    useState<DocumentUploadResponse | null>(null);
  const [duplicateBanner, setDuplicateBanner] =
    useState<DuplicateBannerState | null>(null);

  // -------------------------------------------------------------------------
  // Archive Table State (Tab 1)
  // -------------------------------------------------------------------------
  const [documents, setDocuments] = useState<DocumentListItem[]>([]);
  const [totalDocs, setTotalDocs] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const pageSize = 20;

  const [docTypeFilter, setDocTypeFilter] = useState<DocTypeFilter>("ALL");
  const [reviewStatusFilter, setReviewStatusFilter] =
    useState<ReviewStatusFilter>("ALL");
  const [uncertainOnly, setUncertainOnly] = useState(false);

  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);
  const [reviewSuccessMsg, setReviewSuccessMsg] = useState<string | null>(null);
  const [downloadingId, setDownloadingId] = useState<number | null>(null);

  // -------------------------------------------------------------------------
  // OCR Review Modal State
  // -------------------------------------------------------------------------
  const [activeReviewDocId, setActiveReviewDocId] = useState<number | null>(
    null,
  );

  // -------------------------------------------------------------------------
  // Tab 2: Live Automation Inbox State
  // -------------------------------------------------------------------------
  const rfqDropInputRef = useRef<HTMLInputElement | null>(null);
  const supplierDropInputRef = useRef<HTMLInputElement | null>(null);

  const [autoRunAgent, setAutoRunAgent] = useState(true);

  // Customer RFQ Dropzone
  const [rfqDragging, setRfqDragging] = useState(false);
  const [rfqDropping, setRfqDropping] = useState(false);
  const [rfqDropError, setRfqDropError] = useState<string | null>(null);
  const [rfqDropResult, setRfqDropResult] =
    useState<AutomationDropResponse | null>(null);

  // Supplier Quote Dropzone
  const [casesList, setCasesList] = useState<CaseListItem[]>([]);
  const [casesLoading, setCasesLoading] = useState(false);
  const [selectedSupplierCaseId, setSelectedSupplierCaseId] = useState("");
  const [supplierDragging, setSupplierDragging] = useState(false);
  const [supplierDropping, setSupplierDropping] = useState(false);
  const [supplierDropError, setSupplierDropError] = useState<string | null>(
    null,
  );
  const [supplierDropResult, setSupplierDropResult] =
    useState<AutomationDropResponse | null>(null);

  // Local Folder Scan
  const [scanningInbox, setScanningInbox] = useState(false);
  const [scanResult, setScanResult] =
    useState<AutomationScanInboxResponse | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);

  // Automation Jobs Table
  const [jobs, setJobs] = useState<AutomationJobItem[]>([]);
  const [jobsTotal, setJobsTotal] = useState(0);
  const [jobsPage, setJobsPage] = useState(1);
  const [jobsTotalPages, setJobsTotalPages] = useState(1);
  const [jobStatusFilter, setJobStatusFilter] =
    useState<JobStatusFilter>("ALL");
  const [jobTypeFilter, setJobTypeFilter] = useState<JobTypeFilter>("ALL");
  const [jobsLoading, setJobsLoading] = useState(false);
  const [jobsError, setJobsError] = useState<string | null>(null);
  const [retryingJobId, setRetryingJobId] = useState<number | null>(null);
  const [retryFeedback, setRetryFeedback] = useState<string | null>(null);

  // -------------------------------------------------------------------------
  // Loaders
  // -------------------------------------------------------------------------
  const loadDocuments = useCallback(async () => {
    setListLoading(true);
    setListError(null);
    try {
      const params = new URLSearchParams();
      params.set("page", String(page));
      params.set("page_size", String(pageSize));
      if (docTypeFilter !== "ALL") {
        params.set("document_type", docTypeFilter);
      }
      if (reviewStatusFilter !== "ALL") {
        params.set("review_status", reviewStatusFilter);
      }
      if (uncertainOnly) {
        params.set("is_uncertain", "true");
      }

      const data = await apiFetch<DocumentListResponse>(
        `/api/v1/documents?${params.toString()}`,
      );
      setDocuments(Array.isArray(data.items) ? data.items : []);
      setTotalDocs(data.total ?? 0);
      setTotalPages(Math.max(1, data.total_pages ?? 1));
    } catch (err) {
      setListError(
        formatError(err, "업로드 문서 목록을 불러오지 못했습니다."),
      );
    } finally {
      setListLoading(false);
    }
  }, [docTypeFilter, page, reviewStatusFilter, uncertainOnly]);

  const loadCasesForDropdown = useCallback(async () => {
    setCasesLoading(true);
    try {
      const data = await apiFetch<CaseListResponse>(
        "/api/v1/cases?page=1&page_size=50",
      );
      const items = Array.isArray(data.items) ? data.items : [];
      setCasesList(items);
      setSelectedSupplierCaseId((prev) => {
        if (prev && items.some((c) => String(c.id) === prev)) return prev;
        return items.length > 0 ? String(items[0].id) : "";
      });
    } catch {
      // Keep dropdown non-blocking if case list fails transiently
    } finally {
      setCasesLoading(false);
    }
  }, []);

  const loadAutomationJobs = useCallback(async () => {
    setJobsLoading(true);
    setJobsError(null);
    try {
      const params = new URLSearchParams();
      params.set("page", String(jobsPage));
      params.set("page_size", "20");
      if (jobStatusFilter !== "ALL") {
        params.set("status", jobStatusFilter);
      }
      if (jobTypeFilter !== "ALL") {
        params.set("job_type", jobTypeFilter);
      }
      const data = await apiFetch<AutomationJobListResponse>(
        `/api/v1/automation/jobs?${params.toString()}`,
      );
      setJobs(Array.isArray(data.items) ? data.items : []);
      setJobsTotal(data.total ?? 0);
      setJobsTotalPages(Math.max(1, data.total_pages ?? 1));
    } catch (err) {
      setJobsError(
        formatError(err, "자동화 작업 실행 이력을 불러오지 못했습니다."),
      );
    } finally {
      setJobsLoading(false);
    }
  }, [jobsPage, jobStatusFilter, jobTypeFilter]);

  useEffect(() => {
    void loadDocuments();
  }, [loadDocuments]);

  useEffect(() => {
    if (activeTab === "automation") {
      void loadAutomationJobs();
      void loadCasesForDropdown();
    }
  }, [activeTab, loadAutomationJobs, loadCasesForDropdown]);

  // -------------------------------------------------------------------------
  // Tab 1 Handlers
  // -------------------------------------------------------------------------
  function handleSelectFile(file: File | null) {
    setUploadError(null);
    setDuplicateBanner(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const validationErr = validateUploadFile(file);
    if (validationErr) {
      setUploadError(validationErr);
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
  }

  function handleFileInputChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0] ?? null;
    handleSelectFile(file);
    e.target.value = "";
  }

  function handleDragOver(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    if (!isDragging) setIsDragging(true);
  }

  function handleDragLeave(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0] ?? null;
    handleSelectFile(file);
  }

  async function handleUploadSubmit(e: FormEvent) {
    e.preventDefault();
    setUploadError(null);
    setUploadResult(null);
    setDuplicateBanner(null);

    if (!selectedFile) {
      setUploadError("업로드할 문서를 먼저 선택하거나 드롭해 주세요.");
      return;
    }

    const fileValidationErr = validateUploadFile(selectedFile);
    if (fileValidationErr) {
      setUploadError(fileValidationErr);
      return;
    }

    const trimmedCaseId = uploadCaseId.trim();
    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("document_type", uploadDocType);

    if (uploadDocType === "CUSTOMER_RFQ") {
      formData.append("auto_create_case", autoCreateCase ? "true" : "false");
      if (!autoCreateCase && trimmedCaseId !== "") {
        const parsedId = Number(trimmedCaseId);
        if (!Number.isInteger(parsedId) || parsedId <= 0) {
          setUploadError("거래 건 번호(ID)는 양의 정수(예: 1)로 입력해 주세요.");
          return;
        }
        formData.append("case_id", trimmedCaseId);
      }
    } else {
      if (trimmedCaseId === "") {
        setUploadError(
          "공급업체 회신 견적 업로드 시 연결할 대상 거래 건 ID는 필수입니다.",
        );
        return;
      }
      const parsedId = Number(trimmedCaseId);
      if (!Number.isInteger(parsedId) || parsedId <= 0) {
        setUploadError(
          "대상 거래 건 ID는 양의 정수(예: 1)로 입력해 주세요.",
        );
        return;
      }
      formData.append("case_id", trimmedCaseId);
      if (uploadSupplierCode.trim() !== "") {
        formData.append("erp_supplier_code", uploadSupplierCode.trim());
      }
    }

    setUploading(true);
    try {
      const res = await apiFetch<DocumentUploadResponse>(
        "/api/v1/documents/upload",
        {
          method: "POST",
          body: formData,
        },
      );
      setUploadResult(res);
      setSelectedFile(null);
      setPage(1);
      await loadDocuments();
      setActiveReviewDocId(res.document_id);
    } catch (err) {
      if (
        err instanceof ApiError &&
        (err.status === 409 || err.code === "DUPLICATE_DOCUMENT")
      ) {
        const rawDocId = err.details?.existing_document_id;
        const rawCaseId = err.details?.existing_case_id;
        const existingDocumentId =
          typeof rawDocId === "number"
            ? rawDocId
            : typeof rawDocId === "string" && rawDocId.trim() !== ""
              ? Number(rawDocId)
              : null;
        const existingCaseId =
          typeof rawCaseId === "number"
            ? rawCaseId
            : typeof rawCaseId === "string" && rawCaseId.trim() !== ""
              ? Number(rawCaseId)
              : null;

        setDuplicateBanner({
          message:
            err.message ||
            "동일한 SHA-256 해시를 가진 문서가 이미 업로드되어 있습니다.",
          existingDocumentId:
            existingDocumentId && !Number.isNaN(existingDocumentId)
              ? existingDocumentId
              : null,
          existingCaseId:
            existingCaseId && !Number.isNaN(existingCaseId)
              ? existingCaseId
              : null,
        });
      } else {
        setUploadError(
          formatError(err, "문서 업로드 및 OCR 분석에 실패했습니다."),
        );
      }
    } finally {
      setUploading(false);
    }
  }

  async function handleDownloadRow(doc: DocumentListItem) {
    setDownloadingId(doc.document_id);
    setListError(null);
    try {
      await apiDownloadBlob(
        `/api/v1/documents/${doc.document_id}/download`,
        doc.file_name,
      );
    } catch (err) {
      setListError(formatError(err, "원본 파일 다운로드에 실패했습니다."));
    } finally {
      setDownloadingId(null);
    }
  }

  function handleReviewed(res: DocumentReviewResponse) {
    const statusText =
      res.review_status === "CONFIRMED" ? "확정 완료" : "검토 대기";
    const caseInfo = res.case_no
      ? ` · 연결 거래 건: ${res.case_no}${
          res.case_status ? ` (${formatCaseStatusLabel(res.case_status)})` : ""
        }`
      : "";
    setReviewSuccessMsg(
      `문서 #${res.document_id} 검토 확정 저장 완료 (${statusText})${caseInfo}`,
    );
    void loadDocuments();
  }

  // -------------------------------------------------------------------------
  // Tab 2: Automation Inbox Handlers
  // -------------------------------------------------------------------------
  async function handleAutomationDrop(
    inboxType: "CUSTOMER_RFQ" | "SUPPLIER_QUOTE",
    file: File | null,
  ) {
    if (!file) return;
    const validationErr = validateUploadFile(file);
    if (inboxType === "CUSTOMER_RFQ") {
      setRfqDropError(null);
      setRfqDropResult(null);
      if (validationErr) {
        setRfqDropError(validationErr);
        return;
      }
      setRfqDropping(true);
    } else {
      setSupplierDropError(null);
      setSupplierDropResult(null);
      if (validationErr) {
        setSupplierDropError(validationErr);
        return;
      }
      if (!selectedSupplierCaseId) {
        setSupplierDropError(
          "공급업체 회신 견적을 연결할 대상 거래 건을 먼저 선택해 주세요.",
        );
        return;
      }
      setSupplierDropping(true);
    }

    try {
      const formData = new FormData();
      formData.append("file", file);
      formData.append("inbox_type", inboxType);
      formData.append("auto_run_agent", autoRunAgent ? "true" : "false");
      if (inboxType === "SUPPLIER_QUOTE" && selectedSupplierCaseId) {
        formData.append("case_id", selectedSupplierCaseId);
      }

      const res = await apiFetch<AutomationDropResponse>(
        "/api/v1/automation/inbox/drop",
        {
          method: "POST",
          body: formData,
        },
      );

      if (inboxType === "CUSTOMER_RFQ") {
        setRfqDropResult(res);
      } else {
        setSupplierDropResult(res);
      }
      setJobsPage(1);
      await Promise.all([
        loadAutomationJobs(),
        loadDocuments(),
        loadCasesForDropdown(),
      ]);
    } catch (err) {
      const msg = formatError(
        err,
        "자동화 인박스 파일 처리 중 오류가 발생했습니다.",
      );
      if (inboxType === "CUSTOMER_RFQ") {
        setRfqDropError(msg);
      } else {
        setSupplierDropError(msg);
      }
      await loadAutomationJobs();
    } finally {
      if (inboxType === "CUSTOMER_RFQ") {
        setRfqDropping(false);
      } else {
        setSupplierDropping(false);
      }
    }
  }

  async function handleScanInbox() {
    setScanningInbox(true);
    setScanError(null);
    setScanResult(null);
    try {
      const res = await apiFetch<AutomationScanInboxResponse>(
        "/api/v1/automation/scan-inbox",
        { method: "POST" },
      );
      setScanResult(res);
      setJobsPage(1);
      await Promise.all([
        loadAutomationJobs(),
        loadDocuments(),
        loadCasesForDropdown(),
      ]);
    } catch (err) {
      setScanError(
        formatError(err, "로컬 감시 폴더 스캔 실행 중 오류가 발생했습니다."),
      );
    } finally {
      setScanningInbox(false);
    }
  }

  async function handleRetryJob(jobId: number) {
    setRetryingJobId(jobId);
    setJobsError(null);
    setRetryFeedback(null);
    try {
      const res = await apiFetch<AutomationDropResponse>(
        `/api/v1/automation/jobs/${jobId}/retry`,
        { method: "POST" },
      );
      const statusText =
        res.status === "SUCCEEDED"
          ? "처리 완료"
          : res.status === "SKIPPED_DUPLICATE"
            ? "중복 파일 건너뜀"
            : "실행 완료";
      setRetryFeedback(
        `작업 #${jobId} 재시도 결과: ${statusText}${
          res.case_no ? ` · 연결 거래 건 ${res.case_no}` : ""
        }${res.message ? ` — ${res.message}` : ""}`,
      );
      await Promise.all([loadAutomationJobs(), loadDocuments()]);
    } catch (err) {
      setJobsError(formatError(err, `작업 #${jobId} 재시도에 실패했습니다.`));
    } finally {
      setRetryingJobId(null);
    }
  }

  return (
    <div className="space-y-5">
      {/* Sub-Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-sm">
          <button
            type="button"
            onClick={() => setActiveTab("archive")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "archive"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <FileCheck2 className="h-3.5 w-3.5" />
            문서 업로드 &amp; OCR 검수 아카이브
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("automation")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition ${
              activeTab === "automation"
                ? "bg-[#0f172a] text-white"
                : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Inbox className="h-3.5 w-3.5" />
            자동화 인박스 (웹 드롭존)
          </button>
        </div>

        <div className="flex items-center gap-2 text-[11px] text-slate-500">
          <ShieldCheck className="h-4 w-4 text-emerald-600" />
          <span>
            SHA-256 중복 차단 · 안전한 구조화 추출 · 프롬프트 인젝션 격리
          </span>
        </div>
      </div>

      {activeTab === "archive" ? (
        <div className="space-y-6">
          {/* --------------------------------------------------------------- */}
          {/* Upload Card                                                     */}
          {/* --------------------------------------------------------------- */}
          <form
            onSubmit={handleUploadSubmit}
            className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  문서 업로드 및 OCR / AI 구조화 분석
                </h2>
                <p className="mt-0.5 text-xs text-slate-500">
                  PDF, 스캔 이미지(PNG/JPG/TIFF), Excel(XLSX), 텍스트(TXT) 파일을
                  업로드하면 원문 추출 후 구조화 검수 모달이 자동으로 열립니다.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setActiveTab("automation")}
                className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3 py-1.5 text-[11px] font-semibold text-sky-800 transition hover:bg-sky-100"
              >
                <Sparkles className="h-3.5 w-3.5" />
                자동화 인박스로 일괄 접수
                <ArrowRight className="h-3 w-3" />
              </button>
            </div>

            <div className="mt-4 grid grid-cols-1 gap-5 lg:grid-cols-12">
              {/* Drag & Drop Zone */}
              <div className="lg:col-span-7">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept={ACCEPT_ATTR}
                  onChange={handleFileInputChange}
                  className="hidden"
                />
                <div
                  onDragOver={handleDragOver}
                  onDragLeave={handleDragLeave}
                  onDrop={handleDrop}
                  onClick={() => fileInputRef.current?.click()}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      fileInputRef.current?.click();
                    }
                  }}
                  className={`flex min-h-[172px] cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-7 text-center transition ${
                    isDragging
                      ? "border-sky-500 bg-sky-50/70"
                      : selectedFile
                        ? "border-emerald-300 bg-emerald-50/40"
                        : "border-slate-300 bg-slate-50/70 hover:border-sky-400 hover:bg-sky-50/30"
                  }`}
                >
                  {selectedFile ? (
                    <div className="flex w-full max-w-md flex-col items-center gap-2">
                      <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-white px-3.5 py-2 shadow-sm">
                        <FileTypeIcon filename={selectedFile.name} />
                        <span className="max-w-[240px] truncate text-xs font-bold text-slate-900">
                          {selectedFile.name}
                        </span>
                        <span className="font-mono text-[11px] text-slate-500">
                          ({formatFileSize(selectedFile.size)})
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedFile(null);
                          }}
                          aria-label="선택 파일 해제"
                          className="ml-1 rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <span className="text-[11px] text-emerald-700">
                        다른 파일로 변경하려면 클릭하거나 새 파일을 드롭하세요.
                      </span>
                    </div>
                  ) : (
                    <>
                      <UploadCloud className="h-8 w-8 text-sky-600" />
                      <span className="mt-2.5 text-xs font-semibold text-slate-800">
                        문서 파일을 여기에 드롭하거나 클릭하여 선택하세요
                      </span>
                      <span className="mt-1 text-[11px] text-slate-500">
                        지원 형식: .pdf, .png, .jpg, .jpeg, .tiff, .tif, .xlsx,
                        .txt · 최대 20MB
                      </span>
                    </>
                  )}
                </div>
              </div>

              {/* Upload Metadata Controls */}
              <div className="flex flex-col justify-between gap-3 rounded-xl border border-slate-200 bg-slate-50/60 p-4 lg:col-span-5">
                <div className="space-y-3">
                  {/* Document type selector */}
                  <div>
                    <label className="mb-1.5 block text-[11px] font-semibold text-slate-700">
                      문서 유형
                    </label>
                    <div className="grid grid-cols-2 gap-2">
                      <button
                        type="button"
                        onClick={() => setUploadDocType("CUSTOMER_RFQ")}
                        className={`rounded-lg border px-3 py-2 text-left text-xs font-semibold transition ${
                          uploadDocType === "CUSTOMER_RFQ"
                            ? "border-sky-500 bg-sky-50 text-sky-900 ring-1 ring-sky-200"
                            : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                        }`}
                      >
                        <div className="text-[10px] font-medium opacity-75">
                          수출 문의 접수
                        </div>
                        <div className="mt-0.5">고객 견적 요청서</div>
                      </button>
                      <button
                        type="button"
                        onClick={() => setUploadDocType("SUPPLIER_QUOTE")}
                        className={`rounded-lg border px-3 py-2 text-left text-xs font-semibold transition ${
                          uploadDocType === "SUPPLIER_QUOTE"
                            ? "border-indigo-500 bg-indigo-50 text-indigo-900 ring-1 ring-indigo-200"
                            : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                        }`}
                      >
                        <div className="text-[10px] font-medium opacity-75">
                          매입 단가 회신
                        </div>
                        <div className="mt-0.5">공급업체 회신 견적</div>
                      </button>
                    </div>
                  </div>

                  {/* Conditional inputs */}
                  {uploadDocType === "CUSTOMER_RFQ" ? (
                    <div className="space-y-2.5">
                      <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700">
                        <input
                          type="checkbox"
                          checked={autoCreateCase}
                          onChange={(e) => setAutoCreateCase(e.target.checked)}
                          className="mt-0.5 h-3.5 w-3.5 rounded border-slate-300 text-sky-600 focus:ring-sky-500"
                        />
                        <span>
                          <span className="font-semibold text-slate-900">
                            신규 거래 건 자동 생성
                          </span>
                          <span className="block text-[11px] text-slate-500">
                            신규 견적 요청서 업로드 시 거래 건을 자동으로
                            생성합니다.
                          </span>
                        </span>
                      </label>

                      {!autoCreateCase && (
                        <div>
                          <label
                            htmlFor="rfq-case-id"
                            className="mb-1 block text-[11px] font-semibold text-slate-700"
                          >
                            기존 거래 건 ID 연결 (선택)
                          </label>
                          <input
                            id="rfq-case-id"
                            type="number"
                            min={1}
                            step={1}
                            value={uploadCaseId}
                            onChange={(e) => setUploadCaseId(e.target.value)}
                            placeholder="예: 1"
                            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-100"
                          />
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      <div>
                        <label
                          htmlFor="quote-case-id"
                          className="mb-1 block text-[11px] font-semibold text-slate-700"
                        >
                          대상 거래 건 ID{" "}
                          <span className="text-rose-600">*</span>
                        </label>
                        <input
                          id="quote-case-id"
                          type="number"
                          min={1}
                          step={1}
                          required
                          value={uploadCaseId}
                          onChange={(e) => setUploadCaseId(e.target.value)}
                          placeholder="필수 (예: 1)"
                          className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
                        />
                      </div>
                      <div>
                        <label
                          htmlFor="quote-supplier-code"
                          className="mb-1 block text-[11px] font-semibold text-slate-700"
                        >
                          공급업체 코드 (권장)
                        </label>
                        <input
                          id="quote-supplier-code"
                          type="text"
                          value={uploadSupplierCode}
                          onChange={(e) =>
                            setUploadSupplierCode(e.target.value)
                          }
                          placeholder="예: SUP-001"
                          className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
                        />
                      </div>
                    </div>
                  )}
                </div>

                <button
                  type="submit"
                  disabled={uploading || !selectedFile}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-[#0f172a] px-4 py-2.5 text-xs font-semibold text-white shadow-sm transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {uploading ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      업로드 및 OCR/AI 추출 진행 중...
                    </>
                  ) : (
                    <>
                      <UploadCloud className="h-4 w-4 text-sky-400" />
                      업로드 및 OCR/AI 분석 실행
                    </>
                  )}
                </button>
              </div>
            </div>

            {/* Upload Feedback Banners */}
            {uploadError && (
              <div className="mt-4 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                <span className="flex-1">{uploadError}</span>
                <button
                  type="button"
                  onClick={() => setUploadError(null)}
                  className="text-rose-400 hover:text-rose-700"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            )}

            {duplicateBanner && (
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-900">
                <div className="flex items-start gap-2.5">
                  <CopyCheck className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                  <div>
                    <p className="font-bold">중복 문서 감지 (SHA-256 일치)</p>
                    <p className="mt-0.5 text-[11px] text-amber-800">
                      {duplicateBanner.message}
                      {duplicateBanner.existingDocumentId
                        ? ` (기존 문서 #${duplicateBanner.existingDocumentId}`
                        : ""}
                      {duplicateBanner.existingCaseId
                        ? `, 거래 건 #${duplicateBanner.existingCaseId})`
                        : duplicateBanner.existingDocumentId
                          ? ")"
                          : ""}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  {duplicateBanner.existingDocumentId && (
                    <button
                      type="button"
                      onClick={() =>
                        setActiveReviewDocId(duplicateBanner.existingDocumentId)
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-amber-700"
                    >
                      <Eye className="h-3.5 w-3.5" />
                      기존 문서 열기
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setDuplicateBanner(null)}
                    className="rounded p-1 text-amber-500 hover:text-amber-800"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>
            )}

            {uploadResult && (
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-900">
                <div className="flex items-start gap-2.5">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                  <div>
                    <p className="font-bold">
                      업로드 및 구조화 추출 완료 — {uploadResult.file_name}
                    </p>
                    <p className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-emerald-800">
                      <span>
                        방식:{" "}
                        {formatExtractionMethodLabel(
                          uploadResult.extraction_method,
                        )}
                      </span>
                      <span>·</span>
                      <span>
                        OCR 신뢰도:{" "}
                        {parseConfidence(uploadResult.ocr_confidence)?.toFixed(
                          2,
                        ) ?? "해당 없음"}
                        {parseConfidence(uploadResult.ocr_confidence) !== null
                          ? "%"
                          : ""}
                      </span>
                      {uploadResult.case_no && (
                        <>
                          <span>·</span>
                          <span className="font-mono font-semibold">
                            {uploadResult.case_no}
                          </span>
                        </>
                      )}
                      {uploadResult.injection_warning && (
                        <span className="inline-flex items-center gap-1 rounded bg-rose-100 px-1.5 py-0.5 font-semibold text-rose-700">
                          <ShieldAlert className="h-3 w-3" />
                          인젝션 의심 경고
                        </span>
                      )}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setActiveReviewDocId(uploadResult.document_id)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white shadow-sm hover:bg-emerald-800"
                  >
                    <Eye className="h-3.5 w-3.5" />
                    OCR 검토 열기
                  </button>
                  <button
                    type="button"
                    onClick={() => setUploadResult(null)}
                    className="rounded p-1 text-emerald-500 hover:text-emerald-800"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>
            )}
          </form>

          {/* --------------------------------------------------------------- */}
          {/* Review Success Banner                                           */}
          {/* --------------------------------------------------------------- */}
          {reviewSuccessMsg && (
            <div className="flex items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-900">
              <div className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                <span className="font-semibold">{reviewSuccessMsg}</span>
              </div>
              <button
                type="button"
                onClick={() => setReviewSuccessMsg(null)}
                className="text-emerald-500 hover:text-emerald-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          )}

          {/* --------------------------------------------------------------- */}
          {/* Document Archive Table                                          */}
          {/* --------------------------------------------------------------- */}
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            {/* Table Header & Filters */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-bold text-slate-900">
                    업로드 문서 아카이브 &amp; OCR 검수 대기열
                  </h2>
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700">
                    {totalDocs}건
                  </span>
                </div>
                <p className="mt-0.5 text-xs text-slate-500">
                  OCR 신뢰도 70.00% 미만 불확실 문서 또는 프롬프트 인젝션 경고
                  문서를 우선 검토 후 확정하세요.
                </p>
              </div>

              <button
                type="button"
                onClick={() => void loadDocuments()}
                disabled={listLoading}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 text-slate-500 ${
                    listLoading ? "animate-spin" : ""
                  }`}
                />
                새로고침
              </button>
            </div>

            {/* Filter Pills Bar */}
            <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 bg-slate-50/70 px-5 py-3">
              {/* Document Type Pills */}
              <div className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white p-0.5">
                {(
                  [
                    { key: "ALL", label: "전체 유형" },
                    { key: "CUSTOMER_RFQ", label: "고객 견적 요청서" },
                    { key: "SUPPLIER_QUOTE", label: "공급업체 회신 견적" },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => {
                      setDocTypeFilter(item.key);
                      setPage(1);
                    }}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                      docTypeFilter === item.key
                        ? "bg-[#0f172a] text-white"
                        : "text-slate-600 hover:bg-slate-100"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>

              {/* Review Status Pills */}
              <div className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white p-0.5">
                {(
                  [
                    { key: "ALL", label: "전체 상태" },
                    { key: "PENDING_REVIEW", label: "검토 대기" },
                    { key: "CONFIRMED", label: "확정 완료" },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => {
                      setReviewStatusFilter(item.key);
                      setPage(1);
                    }}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                      reviewStatusFilter === item.key
                        ? "bg-sky-600 text-white"
                        : "text-slate-600 hover:bg-slate-100"
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>

              {/* Uncertain Only Toggle Pill */}
              <button
                type="button"
                onClick={() => {
                  setUncertainOnly((prev) => !prev);
                  setPage(1);
                }}
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-semibold transition ${
                  uncertainOnly
                    ? "border-amber-400 bg-amber-100 text-amber-900"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-amber-50/50"
                }`}
              >
                <AlertTriangle
                  className={`h-3.5 w-3.5 ${
                    uncertainOnly ? "text-amber-700" : "text-amber-500"
                  }`}
                />
                불확실 항목만
              </button>
            </div>

            {listError && (
              <div className="mx-5 mt-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
                <span>{listError}</span>
              </div>
            )}

            {/* Table */}
            <div className="overflow-x-auto">
              <table className="whitespace-nowrap min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                  <tr>
                    <th className="px-4 py-3 text-left">파일명</th>
                    <th className="px-3 py-3 text-left">문서 유형</th>
                    <th className="px-3 py-3 text-left">추출 방식</th>
                    <th className="px-3 py-3 text-left">OCR 신뢰도 / 경고</th>
                    <th className="px-3 py-3 text-left">연결 거래 건</th>
                    <th className="px-3 py-3 text-left">검수 상태</th>
                    <th className="px-3 py-3 text-left">등록일시</th>
                    <th className="px-4 py-3 text-right">작업</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {listLoading && documents.length === 0 ? (
                    <tr>
                      <td
                        colSpan={8}
                        className="px-6 py-12 text-center text-xs text-slate-500"
                      >
                        <Loader2 className="mx-auto mb-2 h-5 w-5 animate-spin text-sky-600" />
                        문서 목록을 불러오는 중입니다...
                      </td>
                    </tr>
                  ) : documents.length === 0 ? (
                    <tr>
                      <td
                        colSpan={8}
                        className="px-6 py-12 text-center text-xs text-slate-500"
                      >
                        조건에 해당하는 업로드 문서가 없습니다. 상단 업로드
                        카드에서 견적 요청서 또는 공급업체 회신 문서를 등록해
                        보세요.
                      </td>
                    </tr>
                  ) : (
                    documents.map((doc) => {
                      const conf = parseConfidence(doc.ocr_confidence);
                      const isLowConf =
                        typeof doc.is_uncertain === "boolean"
                          ? doc.is_uncertain
                          : conf !== null && conf < 70;
                      return (
                        <tr
                          key={doc.document_id}
                          className="transition hover:bg-slate-50/80"
                        >
                          <td className="px-4 py-3">
                            <div className="flex items-start gap-2.5">
                              <div className="mt-0.5">
                                <FileTypeIcon filename={doc.file_name} />
                              </div>
                              <div className="min-w-0">
                                <button
                                  type="button"
                                  onClick={() =>
                                    setActiveReviewDocId(doc.document_id)
                                  }
                                  className="max-w-[240px] truncate text-left font-semibold text-slate-900 hover:text-sky-700 hover:underline"
                                  title={doc.file_name}
                                >
                                  {doc.file_name}
                                </button>
                                <div className="mt-0.5 flex items-center gap-2 font-mono text-[10px] text-slate-400">
                                  <span>#{doc.document_id}</span>
                                  <span>·</span>
                                  <span>
                                    {formatFileSize(doc.file_size_bytes)}
                                  </span>
                                  <span>·</span>
                                  <span title={doc.file_hash_sha256}>
                                    {doc.file_hash_sha256.slice(0, 8)}
                                  </span>
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="whitespace-nowrap px-3 py-3">
                            <DocumentTypeBadge type={doc.document_type} />
                          </td>
                          <td className="whitespace-nowrap px-3 py-3">
                            <ExtractionMethodBadge
                              method={doc.extraction_method}
                            />
                          </td>
                          <td className="px-3 py-3">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span
                                className={`font-mono text-xs font-bold tabular-nums ${
                                  isLowConf
                                    ? "text-amber-700"
                                    : "text-emerald-700"
                                }`}
                              >
                                {conf !== null ? `${conf.toFixed(2)}%` : "-"}
                              </span>
                              {doc.is_uncertain && (
                                <span className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
                                  <AlertTriangle className="h-3 w-3 text-amber-600" />
                                  불확실
                                </span>
                              )}
                              {doc.injection_warning && (
                                <span className="inline-flex items-center gap-1 rounded-full border border-rose-300 bg-rose-50 px-2 py-0.5 text-[10px] font-semibold text-rose-700">
                                  <ShieldAlert className="h-3 w-3 text-rose-600" />
                                  인젝션 경고
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="whitespace-nowrap px-3 py-3">
                            {doc.case_id ? (
                              <Link
                                href={`/cases/${doc.case_id}`}
                                className="inline-flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700 transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-700"
                              >
                                {doc.case_no || `거래 건 #${doc.case_id}`}
                              </Link>
                            ) : (
                              <span className="text-slate-400">-</span>
                            )}
                          </td>
                          <td className="whitespace-nowrap px-3 py-3">
                            <ReviewStatusBadge status={doc.review_status} />
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 font-mono text-[11px] text-slate-500 tabular-nums">
                            {formatTimestamp(doc.created_at)}
                          </td>
                          <td className="whitespace-nowrap px-4 py-3 text-right">
                            <div className="inline-flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() =>
                                  setActiveReviewDocId(doc.document_id)
                                }
                                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 shadow-sm transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-800"
                              >
                                <Eye className="h-3 w-3" />
                                검토/수정
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleDownloadRow(doc)}
                                disabled={downloadingId === doc.document_id}
                                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-600 transition hover:bg-slate-50 disabled:opacity-50"
                              >
                                {downloadingId === doc.document_id ? (
                                  <Loader2 className="h-3 w-3 animate-spin" />
                                ) : (
                                  <Download className="h-3 w-3" />
                                )}
                                다운로드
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

            {/* Pagination Footer */}
            {totalPages > 1 && (
              <div className="flex items-center justify-between border-t border-slate-200 bg-slate-50/70 px-5 py-3 text-xs text-slate-600">
                <span>
                  총 <strong className="font-mono">{totalDocs}</strong>건 ·{" "}
                  <strong className="font-mono">{page}</strong> /{" "}
                  <strong className="font-mono">{totalPages}</strong> 페이지
                </span>
                <div className="inline-flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                    disabled={page <= 1 || listLoading}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    이전
                  </button>
                  <button
                    type="button"
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                    disabled={page >= totalPages || listLoading}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40"
                  >
                    다음
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      ) : (
        /* ----------------------------------------------------------------- */
        /* Tab 2: Live Automation Inbox (Web Dropzone & Folder Watcher)      */
        /* ----------------------------------------------------------------- */
        <div className="space-y-5">
          {/* Automation Controls Header Banner */}
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white px-5 py-4 shadow-sm">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                  실시간 자동화 파이프라인
                </span>
                <h2 className="text-sm font-bold text-slate-900">
                  자동화 인박스 (웹 드롭존 &amp; 감시 폴더 스캔)
                </h2>
              </div>
              <p className="text-xs text-slate-500">
                문서를 투입하면 SHA-256 중복 검사, OCR·구조화 추출, 거래 건
                생성 및 AI 에이전트 자동 분석까지 한 번에 실행됩니다.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-700">
                <input
                  type="checkbox"
                  checked={autoRunAgent}
                  onChange={(e) => setAutoRunAgent(e.target.checked)}
                  className="h-3.5 w-3.5 rounded border-slate-300 text-sky-600 focus:ring-sky-500"
                />
                <span>투입 시 AI 에이전트 자동 실행</span>
              </label>

              <button
                type="button"
                onClick={() => void handleScanInbox()}
                disabled={scanningInbox}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-slate-800 disabled:opacity-60"
              >
                {scanningInbox ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-400" />
                ) : (
                  <FolderSearch className="h-3.5 w-3.5 text-sky-400" />
                )}
                {scanningInbox
                  ? "감시 폴더 스캔 중..."
                  : "로컬 감시 폴더 수동 스캔"}
              </button>
            </div>
          </div>

          {/* Local Folder Scan Feedback */}
          {scanError && (
            <div className="flex items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-800">
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
                <span>{scanError}</span>
              </div>
              <button
                type="button"
                onClick={() => setScanError(null)}
                className="text-rose-400 hover:text-rose-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          )}

          {scanResult && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-sky-200 bg-sky-50/80 px-4 py-3 text-xs text-sky-900">
              <div className="flex items-start gap-2.5">
                <FolderSearch className="mt-0.5 h-4 w-4 shrink-0 text-sky-600" />
                <div>
                  <p className="font-bold">
                    로컬 감시 폴더 스캔 완료 (발견 파일{" "}
                    {scanResult.scanned_files}건)
                  </p>
                  <p className="mt-0.5 text-[11px] text-sky-800">
                    처리 완료{" "}
                    <strong className="font-mono">
                      {scanResult.succeeded_count}건
                    </strong>{" "}
                    · 중복 건너뜀{" "}
                    <strong className="font-mono">
                      {scanResult.skipped_duplicate_count}건
                    </strong>{" "}
                    · 실패{" "}
                    <strong className="font-mono">
                      {scanResult.failed_count}건
                    </strong>
                    {scanResult.scanned_dir && (
                      <span className="ml-2 text-sky-700/80">
                        (경로: {scanResult.scanned_dir})
                      </span>
                    )}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setScanResult(null)}
                className="rounded p-1 text-sky-500 hover:text-sky-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          )}

          {/* Two Live Dropzones */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            {/* Customer RFQ Auto Inbox */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="inline-flex items-center rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 text-[11px] font-semibold text-sky-700">
                    고객 견적 요청서
                  </span>
                  <h3 className="mt-1.5 text-sm font-bold text-slate-900">
                    고객 RFQ 자동 인박스
                  </h3>
                </div>
                <ShieldCheck className="h-5 w-5 shrink-0 text-emerald-500" />
              </div>
              <p className="mt-1 text-xs text-slate-500">
                고객 견적 요청서 파일을 드롭하면 SHA-256 중복 여부를 확인한 뒤
                OCR·구조화 추출, 거래 건 자동 생성 및 AI 초기 분석을 실행합니다.
              </p>

              <input
                ref={rfqDropInputRef}
                type="file"
                accept={ACCEPT_ATTR}
                onChange={(e) => {
                  const file = e.target.files?.[0] ?? null;
                  e.target.value = "";
                  void handleAutomationDrop("CUSTOMER_RFQ", file);
                }}
                className="hidden"
              />

              <div
                role="button"
                tabIndex={0}
                onClick={() => {
                  if (!rfqDropping) rfqDropInputRef.current?.click();
                }}
                onKeyDown={(e) => {
                  if ((e.key === "Enter" || e.key === " ") && !rfqDropping) {
                    e.preventDefault();
                    rfqDropInputRef.current?.click();
                  }
                }}
                onDragOver={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  if (!rfqDragging) setRfqDragging(true);
                }}
                onDragLeave={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setRfqDragging(false);
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setRfqDragging(false);
                  if (rfqDropping) return;
                  const file = e.dataTransfer.files?.[0] ?? null;
                  void handleAutomationDrop("CUSTOMER_RFQ", file);
                }}
                className={`mt-4 flex min-h-[168px] cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-7 text-center transition ${
                  rfqDropping
                    ? "cursor-wait border-sky-400 bg-sky-50/70"
                    : rfqDragging
                      ? "border-sky-500 bg-sky-50/80"
                      : "border-slate-300 bg-slate-50/70 hover:border-sky-400 hover:bg-sky-50/40"
                }`}
              >
                {rfqDropping ? (
                  <>
                    <Loader2 className="h-8 w-8 animate-spin text-sky-600" />
                    <span className="mt-2.5 text-xs font-semibold text-sky-900">
                      고객 견적 요청서 자동 처리 중...
                    </span>
                    <span className="mt-1 text-[11px] text-sky-700">
                      중복 검사 · OCR 추출 · 거래 건 생성을 진행하고 있습니다.
                    </span>
                  </>
                ) : (
                  <>
                    <UploadCloud className="h-8 w-8 text-sky-600" />
                    <span className="mt-2.5 text-xs font-semibold text-slate-800">
                      고객 RFQ 파일을 여기에 드롭하거나 클릭해 즉시 투입
                    </span>
                    <span className="mt-1 text-[11px] text-slate-500">
                      동일 파일 재투입 시 SHA-256 해시로 중복 실행을 자동
                      차단합니다.
                    </span>
                  </>
                )}
              </div>

              {rfqDropError && (
                <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                  <span className="flex-1">{rfqDropError}</span>
                  <button
                    type="button"
                    onClick={() => setRfqDropError(null)}
                    className="text-rose-400 hover:text-rose-700"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              )}

              {rfqDropResult && (
                <DropResultCard
                  result={rfqDropResult}
                  onDismiss={() => setRfqDropResult(null)}
                  onOpenReview={(docId) => setActiveReviewDocId(docId)}
                />
              )}
            </div>

            {/* Supplier Quote Auto Inbox */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="inline-flex items-center rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-700">
                    공급업체 회신 견적
                  </span>
                  <h3 className="mt-1.5 text-sm font-bold text-slate-900">
                    공급업체 회신 자동 인박스
                  </h3>
                </div>
                <button
                  type="button"
                  onClick={() => void loadCasesForDropdown()}
                  disabled={casesLoading}
                  className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-50"
                >
                  <RefreshCw
                    className={`h-3 w-3 ${casesLoading ? "animate-spin" : ""}`}
                  />
                  거래 건 갱신
                </button>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                대상 거래 건을 선택한 뒤 공급업체 회신 문서를 투입하면 품목별
                단가·납기·원산지를 추출하고 비교표를 자동 갱신합니다.
              </p>

              {/* Target Case Selector */}
              <div className="mt-3">
                <label
                  htmlFor="automation-supplier-case"
                  className="mb-1 block text-[11px] font-semibold text-slate-700"
                >
                  연결할 대상 거래 건 <span className="text-rose-600">*</span>
                </label>
                <select
                  id="automation-supplier-case"
                  value={selectedSupplierCaseId}
                  onChange={(e) => setSelectedSupplierCaseId(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
                >
                  {casesList.length === 0 ? (
                    <option value="">
                      {casesLoading
                        ? "거래 건 목록을 불러오는 중..."
                        : "선택 가능한 거래 건이 없습니다"}
                    </option>
                  ) : (
                    casesList.map((c) => (
                      <option key={c.id} value={String(c.id)}>
                        {c.case_no} · {c.customer_name || "고객사 미지정"} (
                        {formatCaseStatusLabel(c.status)})
                      </option>
                    ))
                  )}
                </select>
              </div>

              <input
                ref={supplierDropInputRef}
                type="file"
                accept={ACCEPT_ATTR}
                onChange={(e) => {
                  const file = e.target.files?.[0] ?? null;
                  e.target.value = "";
                  void handleAutomationDrop("SUPPLIER_QUOTE", file);
                }}
                className="hidden"
              />

              <div
                role="button"
                tabIndex={0}
                onClick={() => {
                  if (!supplierDropping) supplierDropInputRef.current?.click();
                }}
                onKeyDown={(e) => {
                  if (
                    (e.key === "Enter" || e.key === " ") &&
                    !supplierDropping
                  ) {
                    e.preventDefault();
                    supplierDropInputRef.current?.click();
                  }
                }}
                onDragOver={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  if (!supplierDragging) setSupplierDragging(true);
                }}
                onDragLeave={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setSupplierDragging(false);
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setSupplierDragging(false);
                  if (supplierDropping) return;
                  const file = e.dataTransfer.files?.[0] ?? null;
                  void handleAutomationDrop("SUPPLIER_QUOTE", file);
                }}
                className={`mt-3 flex min-h-[126px] cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-5 text-center transition ${
                  supplierDropping
                    ? "cursor-wait border-indigo-400 bg-indigo-50/70"
                    : supplierDragging
                      ? "border-indigo-500 bg-indigo-50/80"
                      : "border-slate-300 bg-slate-50/70 hover:border-indigo-400 hover:bg-indigo-50/40"
                }`}
              >
                {supplierDropping ? (
                  <>
                    <Loader2 className="h-7 w-7 animate-spin text-indigo-600" />
                    <span className="mt-2 text-xs font-semibold text-indigo-900">
                      공급업체 회신 견적 자동 추출 중...
                    </span>
                  </>
                ) : (
                  <>
                    <UploadCloud className="h-7 w-7 text-indigo-600" />
                    <span className="mt-2 text-xs font-semibold text-slate-800">
                      공급업체 회신 견적서 파일을 드롭하거나 클릭해 투입
                    </span>
                    <span className="mt-1 text-[11px] text-slate-500">
                      원산지 불일치 자동 감지 및 공급업체 비교표 자동
                      반영
                    </span>
                  </>
                )}
              </div>

              {supplierDropError && (
                <div className="mt-3 flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                  <span className="flex-1">{supplierDropError}</span>
                  <button
                    type="button"
                    onClick={() => setSupplierDropError(null)}
                    className="text-rose-400 hover:text-rose-700"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              )}

              {supplierDropResult && (
                <DropResultCard
                  result={supplierDropResult}
                  onDismiss={() => setSupplierDropResult(null)}
                  onOpenReview={(docId) => setActiveReviewDocId(docId)}
                />
              )}
            </div>
          </div>

          {/* Automation Jobs Execution History Table */}
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
              <div>
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-bold text-slate-900">
                    자동화 작업 실행 이력
                  </h3>
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700">
                    {jobsTotal}건
                  </span>
                </div>
                <p className="mt-0.5 text-xs text-slate-500">
                  자동화 인박스 투입 및 폴더 스캔 실행 내역을 확인하고, 실패한
                  작업은 즉시 재시도할 수 있습니다.
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <select
                  aria-label="자동화 작업 유형 필터"
                  value={jobTypeFilter}
                  onChange={(e) => {
                    setJobTypeFilter(e.target.value as JobTypeFilter);
                    setJobsPage(1);
                  }}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="ALL">전체 유형</option>
                  <option value="WATCH_CUSTOMER_RFQ">
                    고객 견적 요청 접수
                  </option>
                  <option value="WATCH_SUPPLIER_QUOTE">
                    공급업체 회신 추출
                  </option>
                </select>
                <select
                  aria-label="자동화 작업 상태 필터"
                  value={jobStatusFilter}
                  onChange={(e) => {
                    setJobStatusFilter(e.target.value as JobStatusFilter);
                    setJobsPage(1);
                  }}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="ALL">전체 상태</option>
                  <option value="QUEUED">대기</option>
                  <option value="RUNNING">실행 중</option>
                  <option value="SUCCEEDED">완료</option>
                  <option value="SKIPPED_DUPLICATE">중복 건너뜀</option>
                  <option value="FAILED">실패</option>
                </select>
                <button
                  type="button"
                  onClick={() => void loadAutomationJobs()}
                  disabled={jobsLoading}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 text-slate-500 ${
                      jobsLoading ? "animate-spin" : ""
                    }`}
                  />
                  새로고침
                </button>
              </div>
            </div>

            {retryFeedback && (
              <div className="mx-5 mt-4 flex items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-800">
                <div className="flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
                  <span>{retryFeedback}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setRetryFeedback(null)}
                  className="text-emerald-500 hover:text-emerald-800"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            )}

            {jobsError && (
              <div className="mx-5 mt-4 flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800">
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
                <span>{jobsError}</span>
              </div>
            )}

            <div className="overflow-x-auto">
              <table className="whitespace-nowrap min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                  <tr>
                    <th className="px-4 py-3 text-left">파일명</th>
                    <th className="px-3 py-3 text-left">해시 (앞 12자)</th>
                    <th className="px-3 py-3 text-left">작업 유형</th>
                    <th className="px-3 py-3 text-left">상태</th>
                    <th className="px-3 py-3 text-left">연결 거래 건</th>
                    <th className="px-3 py-3 text-left">실행 일시 / 요약</th>
                    <th className="px-4 py-3 text-right">작업</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {jobsLoading && jobs.length === 0 ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="px-6 py-12 text-center text-xs text-slate-500"
                      >
                        <Loader2 className="mx-auto mb-2 h-5 w-5 animate-spin text-sky-600" />
                        자동화 작업 실행 이력을 불러오는 중입니다...
                      </td>
                    </tr>
                  ) : jobs.length === 0 ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="px-6 py-12 text-center text-xs text-slate-500"
                      >
                        기록된 자동화 작업 이력이 없습니다. 위 드롭존에 파일을
                        투입하거나 로컬 감시 폴더를 스캔해 보세요.
                      </td>
                    </tr>
                  ) : (
                    jobs.map((job) => {
                      const jobId = getJobId(job);
                      const fileName = getFileBaseName(
                        job.file_name || job.watched_file_path,
                      );
                      const fileHash = getJobHash(job);
                      const isRetrying = retryingJobId === jobId;
                      const jobSummary = formatJobSummary(job);

                      return (
                        <tr
                          key={jobId}
                          className="transition hover:bg-slate-50/80"
                        >
                          <td className="px-4 py-3">
                            <div className="flex items-center gap-2">
                              <FileTypeIcon filename={fileName} />
                              <div className="min-w-0">
                                <div
                                  className="max-w-[220px] truncate font-semibold text-slate-900"
                                  title={fileName}
                                >
                                  {fileName}
                                </div>
                                <div className="font-mono text-[10px] text-slate-400">
                                  작업 #{jobId}
                                  {typeof job.attempt_count === "number" &&
                                  job.attempt_count > 0
                                    ? ` · 시도 ${job.attempt_count}회`
                                    : ""}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 font-mono text-[11px] text-slate-500">
                            {fileHash ? (
                              <span title={fileHash}>
                                {fileHash.slice(0, 12)}
                              </span>
                            ) : (
                              "-"
                            )}
                          </td>
                          <td className="whitespace-nowrap px-3 py-3 font-medium text-slate-700">
                            {formatJobTypeLabel(job.job_type)}
                          </td>
                          <td className="whitespace-nowrap px-3 py-3">
                            <AutomationStatusBadge status={job.status} />
                          </td>
                          <td className="whitespace-nowrap px-3 py-3">
                            {job.case_id ? (
                              <Link
                                href={`/cases/${job.case_id}`}
                                className="inline-flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700 transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-700"
                              >
                                {job.case_no || `거래 건 #${job.case_id}`}
                                <ExternalLink className="h-3 w-3" />
                              </Link>
                            ) : (
                              <span className="text-slate-400">-</span>
                            )}
                          </td>
                          <td className="max-w-[260px] px-3 py-3">
                            <div className="font-mono text-[11px] text-slate-500 tabular-nums">
                              {formatTimestamp(job.created_at)}
                            </div>
                            {job.error_message ? (
                              <div
                                className="mt-0.5 truncate text-[11px] text-rose-600"
                                title={job.error_message}
                              >
                                {job.error_message}
                              </div>
                            ) : jobSummary ? (
                              <div
                                className="mt-0.5 truncate text-[11px] text-slate-500"
                                title={jobSummary}
                              >
                                {jobSummary}
                              </div>
                            ) : null}
                          </td>
                          <td className="whitespace-nowrap px-4 py-3 text-right">
                            <div className="inline-flex items-center gap-1.5">
                              {job.status === "FAILED" && (
                                <button
                                  type="button"
                                  disabled={isRetrying}
                                  onClick={() => void handleRetryJob(jobId)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1 text-[11px] font-semibold text-amber-900 transition hover:bg-amber-100 disabled:opacity-50"
                                >
                                  {isRetrying ? (
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                  ) : (
                                    <RotateCcw className="h-3 w-3" />
                                  )}
                                  재시도
                                </button>
                              )}
                              {job.document_id && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setActiveReviewDocId(job.document_id)
                                  }
                                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:border-sky-300 hover:bg-sky-50 hover:text-sky-700"
                                >
                                  <Eye className="h-3 w-3" />
                                  문서 보기
                                </button>
                              )}
                              {job.status !== "FAILED" && !job.document_id && (
                                <span className="text-slate-400">-</span>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>

            {jobsTotalPages > 1 && (
              <div className="flex items-center justify-between border-t border-slate-200 bg-slate-50/70 px-5 py-3 text-xs text-slate-600">
                <span>
                  총 <strong className="font-mono">{jobsTotal}</strong>건 ·{" "}
                  <strong className="font-mono">{jobsPage}</strong> /{" "}
                  <strong className="font-mono">{jobsTotalPages}</strong> 페이지
                </span>
                <div className="inline-flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setJobsPage((p) => Math.max(1, p - 1))}
                    disabled={jobsPage <= 1 || jobsLoading}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40"
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    이전
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      setJobsPage((p) => Math.min(jobsTotalPages, p + 1))
                    }
                    disabled={jobsPage >= jobsTotalPages || jobsLoading}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40"
                  >
                    다음
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* OCR Review Modal */}
      {activeReviewDocId !== null && (
        <OcrReviewModal
          documentId={activeReviewDocId}
          onClose={() => setActiveReviewDocId(null)}
          onReviewed={handleReviewed}
          onUpdated={() => {
            void loadDocuments();
          }}
        />
      )}
    </div>
  );
}
