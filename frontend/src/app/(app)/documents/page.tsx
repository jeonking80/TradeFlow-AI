"use client";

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
  Eye,
  FileCheck2,
  FileSpreadsheet,
  FileText,
  FolderSearch,
  Image as ImageIcon,
  Inbox,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  UploadCloud,
  X,
} from "lucide-react";

import { OcrReviewModal } from "@/components/documents/OcrReviewModal";
import { ApiError, apiDownloadBlob, apiFetch } from "@/lib/api";
import type {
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

function parseConfidence(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const num = Number(value);
  if (Number.isNaN(num)) return null;
  return Math.max(0, Math.min(100, num));
}

function formatError(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    return `${err.code}: ${err.message}`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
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
      <span className="inline-flex items-center rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-sky-700">
        CUSTOMER_RFQ
      </span>
    );
  }
  if (type === "SUPPLIER_QUOTE") {
    return (
      <span className="inline-flex items-center rounded-md border border-indigo-200 bg-indigo-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-indigo-700">
        SUPPLIER_QUOTE
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-md border border-violet-200 bg-violet-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-violet-700">
      KNOWLEDGE_DOC
    </span>
  );
}

function ExtractionMethodBadge({
  method,
}: {
  method: ExtractionMethod | null | undefined;
}) {
  if (!method) {
    return (
      <span className="font-mono text-[11px] text-slate-400">-</span>
    );
  }
  const colorMap: Record<ExtractionMethod, string> = {
    PYMUPDF: "border-emerald-200 bg-emerald-50 text-emerald-700",
    TESSERACT_OCR: "border-amber-200 bg-amber-50 text-amber-800",
    OPENPYXL: "border-teal-200 bg-teal-50 text-teal-700",
    PLAIN_TEXT: "border-slate-200 bg-slate-100 text-slate-700",
  };
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${colorMap[method]}`}
    >
      {method}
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

export default function DocumentsInboxPage() {
  const [activeTab, setActiveTab] = useState<DocumentsTab>("archive");

  // -------------------------------------------------------------------------
  // Upload Form State (Tab 1)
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
  // Tab 2 Preview Notice
  // -------------------------------------------------------------------------
  const [dropNotice, setDropNotice] = useState<string | null>(null);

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

  useEffect(() => {
    void loadDocuments();
  }, [loadDocuments]);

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
    // Allow re-selecting the exact same file after reset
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
          setUploadError("Case ID는 양의 정수(예: 1)로 입력해 주세요.");
          return;
        }
        formData.append("case_id", trimmedCaseId);
      }
    } else {
      if (trimmedCaseId === "") {
        setUploadError(
          "공급업체 회신 견적(SUPPLIER_QUOTE) 업로드 시 대상 Case ID(case_id)는 필수입니다.",
        );
        return;
      }
      const parsedId = Number(trimmedCaseId);
      if (!Number.isInteger(parsedId) || parsedId <= 0) {
        setUploadError("대상 Case ID(case_id)는 양의 정수(예: 1)로 입력해 주세요.");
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
      // Open OCR Review Modal automatically for immediate human verification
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
    const caseInfo = res.case_no
      ? ` · 연결 거래 건: ${res.case_no}${
          res.case_status ? ` (${res.case_status})` : ""
        }`
      : "";
    setReviewSuccessMsg(
      `문서 #${res.document_id} 검토 확정 저장 완료 (${res.review_status})${caseInfo}`,
    );
    void loadDocuments();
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
            자동화 인박스 (Dropzone Simulator)
          </button>
        </div>

        <div className="flex items-center gap-2 text-[11px] text-slate-500">
          <ShieldCheck className="h-4 w-4 text-emerald-600" />
          <span>
            SHA-256 중복 차단 · Tool-Disabled LLM 추출(`tools=[]`) · Prompt
            Injection 격리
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
                  업로드하면 원문 추출 후 구조화 JSON 검수 모달이 자동으로 열립니다.
                </p>
              </div>
              <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 font-mono text-[10px] font-semibold text-slate-600">
                POST /api/v1/documents/upload
              </span>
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
                  {/* document_type selector */}
                  <div>
                    <label className="mb-1.5 block text-[11px] font-semibold text-slate-700">
                      문서 유형 (`document_type`)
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
                        <div className="font-mono text-[10px] opacity-80">
                          CUSTOMER_RFQ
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
                        <div className="font-mono text-[10px] opacity-80">
                          SUPPLIER_QUOTE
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
                            거래 건(Case) 자동 생성 (`auto_create_case`)
                          </span>
                          <span className="block text-[11px] text-slate-500">
                            신규 RFQ 업로드 시 `CASE-2026-XXX`를 자동 생성합니다.
                          </span>
                        </span>
                      </label>

                      {!autoCreateCase && (
                        <div>
                          <label
                            htmlFor="rfq-case-id"
                            className="mb-1 block text-[11px] font-semibold text-slate-700"
                          >
                            기존 Case ID 연결 (선택)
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
                          대상 Case ID (`case_id`){" "}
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
                          ERP 공급업체 코드 (권장)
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
                    <p className="font-bold">
                      중복 문서 감지 (`409 DUPLICATE_DOCUMENT`)
                    </p>
                    <p className="mt-0.5 text-[11px] text-amber-800">
                      {duplicateBanner.message}
                      {duplicateBanner.existingDocumentId
                        ? ` (기존 문서 ID: #${duplicateBanner.existingDocumentId}`
                        : ""}
                      {duplicateBanner.existingCaseId
                        ? `, Case ID: #${duplicateBanner.existingCaseId})`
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
                      <span>방식: {uploadResult.extraction_method || "-"}</span>
                      <span>·</span>
                      <span>
                        OCR 신뢰도:{" "}
                        {parseConfidence(uploadResult.ocr_confidence)?.toFixed(
                          2,
                        ) ?? "N/A"}
                        %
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
                  OCR 신뢰도 70.00% 미만(`is_uncertain`) 또는 프롬프트 인젝션
                  경고 문서를 우선 검토 후 확정하세요.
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
                    { key: "CUSTOMER_RFQ", label: "CUSTOMER_RFQ" },
                    { key: "SUPPLIER_QUOTE", label: "SUPPLIER_QUOTE" },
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
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                  <tr>
                    <th className="px-4 py-3 text-left">파일명</th>
                    <th className="px-3 py-3 text-left">문서 유형</th>
                    <th className="px-3 py-3 text-left">추출 방식</th>
                    <th className="px-3 py-3 text-left">OCR 신뢰도 / 경고</th>
                    <th className="px-3 py-3 text-left">연결 Case</th>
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
                        카드에서 RFQ 또는 공급업체 회신 문서를 등록해 보세요.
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
                                {conf !== null ? `${conf.toFixed(2)}%` : "N/A"}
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
                            {doc.case_no ? (
                              <span className="inline-flex items-center rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700">
                                {doc.case_no}
                              </span>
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
        /* Tab 2: Automation Inbox (Dropzone Simulator) — STEP 8 Preview     */
        /* ----------------------------------------------------------------- */
        <div className="space-y-5">
          {/* STEP 8 Preview Banner + Quick Switch to Live Tab 1 */}
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-sky-200 bg-sky-50/80 px-5 py-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <span className="rounded-full bg-sky-600 px-2.5 py-0.5 font-mono text-[10px] font-bold text-white">
                  STEP 8 RPA PREVIEW
                </span>
                <h2 className="text-sm font-bold text-slate-900">
                  자동화 인박스 (Web Dropzone Simulator &amp; Folder Watcher)
                </h2>
              </div>
              <p className="text-xs text-slate-700">
                이 탭은 STEP 8 RPA 자동화 파이프라인(`POST
                /api/v1/automation/inbox/drop`, `GET /api/v1/automation/jobs`,
                `POST /api/v1/automation/scan-inbox`)과 연결될 예정입니다. 지금
                바로 수동 문서 업로드 및 OCR 검수를 진행하려면 1번 탭을
                이용하세요.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setActiveTab("archive")}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0f172a] px-4 py-2 text-xs font-semibold text-white shadow-sm transition hover:bg-slate-800"
            >
              문서 업로드 &amp; OCR 검수로 이동
              <ArrowRight className="h-3.5 w-3.5 text-sky-400" />
            </button>
          </div>

          {dropNotice && (
            <div className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-4 py-3 text-xs text-slate-700 shadow-sm">
              <span>{dropNotice}</span>
              <button
                type="button"
                onClick={() => setDropNotice(null)}
                className="text-slate-400 hover:text-slate-700"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {/* Two RPA Dropzone Preview Cards */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            {/* Customer RFQ Dropzone Preview */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between">
                <div>
                  <span className="rounded bg-sky-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-sky-700">
                    CUSTOMER_RFQ · STEP 8
                  </span>
                  <h3 className="mt-1.5 text-sm font-bold text-slate-900">
                    Customer RFQ Inbox (고객 견적 요청 자동 접수)
                  </h3>
                </div>
                <ShieldCheck className="h-5 w-5 text-emerald-500" />
              </div>
              <p className="mt-1 text-xs text-slate-500">
                파일 투입 → SHA-256 중복 차단 → PyMuPDF/Tesseract OCR → Gemini
                Structured Output(`tools=[]`) → Case 생성 &amp; Agent 자동 실행
              </p>

              <button
                type="button"
                onClick={() =>
                  setDropNotice(
                    "Customer RFQ Dropzone 시뮬레이터(POST /api/v1/automation/inbox/drop)는 STEP 8에서 활성화됩니다. 현재는 '문서 업로드 & OCR 검수 아카이브' 탭에서 즉시 업로드 및 검수할 수 있습니다.",
                  )
                }
                className="mt-4 flex w-full flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50/70 px-6 py-8 text-center transition hover:border-sky-400 hover:bg-sky-50/40"
              >
                <UploadCloud className="h-8 w-8 text-sky-600" />
                <span className="mt-2.5 text-xs font-semibold text-slate-800">
                  RFQ PDF / 스캔 이미지 / Excel 자동 투입 프리뷰
                </span>
                <span className="mt-1 text-[11px] text-slate-500">
                  동일 해시 재투입 시 SKIPPED_DUPLICATE 자동 처리 (STEP 8)
                </span>
              </button>
            </div>

            {/* Supplier Quote Dropzone Preview */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <span className="rounded bg-indigo-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-indigo-700">
                    SUPPLIER_QUOTE · STEP 8
                  </span>
                  <h3 className="mt-1.5 text-sm font-bold text-slate-900">
                    Supplier Quote Inbox (공급업체 회신 자동 추출)
                  </h3>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    setDropNotice(
                      "로컬 감시 폴더 수동 스캔 API(POST /api/v1/automation/scan-inbox)는 STEP 8에서 활성화됩니다.",
                    )
                  }
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-600 hover:bg-slate-50"
                >
                  <FolderSearch className="h-3.5 w-3.5 text-sky-600" />
                  폴더 스캔
                </button>
              </div>
              <p className="mt-1 text-xs text-slate-500">
                회신 PDF 투입 → 품목별 단가(`unit_price`)·납기(`lead_time_days`)·
                원산지 추출 → 결정론적 공급업체 비교 매트릭스 자동 갱신
              </p>

              <button
                type="button"
                onClick={() =>
                  setDropNotice(
                    "Supplier Quote Dropzone 시뮬레이터(POST /api/v1/automation/inbox/drop)는 STEP 8에서 활성화됩니다. 현재는 '문서 업로드 & OCR 검수 아카이브' 탭에서 SUPPLIER_QUOTE를 바로 업로드할 수 있습니다.",
                  )
                }
                className="mt-4 flex w-full flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50/70 px-6 py-8 text-center transition hover:border-indigo-400 hover:bg-indigo-50/40"
              >
                <UploadCloud className="h-8 w-8 text-indigo-600" />
                <span className="mt-2.5 text-xs font-semibold text-slate-800">
                  공급업체 회신 견적서 PDF 자동 투입 프리뷰
                </span>
                <span className="mt-1 text-[11px] text-slate-500">
                  원산지 불일치 자동 감지(`origin_mismatch_flag`) · Prompt
                  Injection 격리
                </span>
              </button>
            </div>
          </div>

          {/* Automation Jobs Preview Table */}
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  자동화 작업 실행 이력 (Automation Jobs — STEP 8 예정)
                </h3>
                <p className="text-[11px] text-slate-500">
                  상태: QUEUED · RUNNING · SUCCEEDED · SKIPPED_DUPLICATE · FAILED
                </p>
              </div>
              <RefreshCw className="h-4 w-4 text-slate-400" />
            </div>
            <div className="px-6 py-10 text-center text-xs text-slate-500">
              STEP 8에서 `GET /api/v1/automation/jobs` 및 `POST
              /api/v1/automation/jobs/&#123;job_id&#125;/retry`가 연결됩니다.
            </div>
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
